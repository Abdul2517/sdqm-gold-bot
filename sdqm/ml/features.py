"""Features for a future setup-quality model, built ONLY from data available at decision time (no look-ahead)."""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

from ..strategies.base import StrategySignal


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def setup_features(data: Dict[str, pd.DataFrame], signal: StrategySignal, entry_tf: str = "M15") -> Dict[str, Optional[float]]:
    e = data[entry_tf]
    f: Dict[str, Optional[float]] = {"side_buy": 1.0 if signal.side == "buy" else 0.0, "hour": float(pd.Timestamp(e["time"].iloc[-1]).hour)}
    atr = _atr(e)
    a = float(atr.iloc[-1]) if len(atr) and not np.isnan(atr.iloc[-1]) else None
    f["atr"] = a
    past = atr.iloc[-501:-1].dropna()
    f["atr_percentile"] = float((past < a).mean() * 100) if a is not None and len(past) >= 50 else None
    c = e["close"].to_numpy(dtype=float)
    if len(c) > 49:
        path = float(np.abs(np.diff(c[-49:])).sum())
        f["efficiency_ratio"] = abs(c[-1] - c[-49]) / path if path else None
    else:
        f["efficiency_ratio"] = None
    risk, reward = abs(signal.entry_hint - signal.sl), abs(signal.tp - signal.entry_hint)
    f["planned_rr"] = reward / risk if risk else None
    f["stop_atr"] = risk / a if a else None
    f["spread_price"] = float(e["spread"].iloc[-1]) * 0.001 if "spread" in e else None
    return f
