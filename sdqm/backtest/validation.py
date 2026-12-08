"""
In-sample / out-of-sample and walk-forward evaluation.

Important and honest: neither strategy has fitted parameters here. Version A has no implemented rules and Version B is a
fixed parameter set, so nothing is optimised on the in-sample data. These tools therefore measure STABILITY: does the same
fixed configuration behave similarly in different periods? If parameter tuning is ever added, it must use the training
window only and be scored on the test window only.
"""
from __future__ import annotations

import dataclasses
from typing import Dict, List

import pandas as pd

from .engine import BacktestConfig, BacktestResult, Backtester


def _bounds(data, cfg: BacktestConfig):
    t = data[cfg.entry_tf]["time"].sort_values().reset_index(drop=True)
    first, last = t.iloc[min(cfg.warmup_bars, len(t) - 1)], t.iloc[-1]
    if cfg.start:                       # a chosen period: earlier history is still used for indicators, never for trades
        first = max(first, pd.Timestamp(cfg.start))
    if cfg.end:
        last = min(last, pd.Timestamp(cfg.end))
    return first, last


def in_out_of_sample(strategy, data: Dict[str, pd.DataFrame], spec, cfg: BacktestConfig, oos_fraction: float = 0.3) -> dict:
    if not 0 < oos_fraction < 1:
        raise ValueError("oos_fraction must be between 0 and 1")
    first, last = _bounds(data, cfg)
    split = first + (last - first) * (1 - oos_fraction)
    ins = Backtester(strategy, data, spec, dataclasses.replace(cfg, start=str(first), end=str(split))).run("in-sample")
    oos = Backtester(strategy, data, spec, dataclasses.replace(cfg, start=str(split + pd.Timedelta(seconds=1)), end=str(last))).run("out-of-sample")
    return {"split_time": split, "in_sample": ins, "out_of_sample": oos,
            "note": "No parameters are optimised, so this measures stability, not overfitting of a fit."}


def walk_forward(strategy, data: Dict[str, pd.DataFrame], spec, cfg: BacktestConfig, n_windows: int = 4,
                 train_fraction: float = 0.6) -> dict:
    if n_windows < 1 or not 0 < train_fraction < 1:
        raise ValueError("need n_windows >= 1 and 0 < train_fraction < 1")
    first, last = _bounds(data, cfg)
    total = last - first
    train_len = total * train_fraction
    test_len = total * (1 - train_fraction) / n_windows
    windows: List[dict] = []
    for k in range(n_windows):
        tr_start = first + test_len * k
        tr_end = tr_start + train_len
        te_end = tr_end + test_len
        train = Backtester(strategy, data, spec, dataclasses.replace(cfg, start=str(tr_start), end=str(tr_end))).run(f"WF{k + 1} train")
        test = Backtester(strategy, data, spec, dataclasses.replace(cfg, start=str(tr_end + pd.Timedelta(seconds=1)), end=str(te_end))).run(f"WF{k + 1} test")
        windows.append({"window": k + 1, "train_start": tr_start, "train_end": tr_end, "test_start": tr_end, "test_end": te_end,
                        "train": train, "test": test})
    oos_trades = pd.concat([w["test"].trades for w in windows if len(w["test"].trades)], ignore_index=True) if any(
        len(w["test"].trades) for w in windows) else pd.DataFrame()
    return {"windows": windows, "oos_trades": oos_trades,
            "oos_trade_count": int(len(oos_trades)), "oos_net_pnl": round(float(oos_trades["pnl"].sum()), 2) if len(oos_trades) else 0.0,
            "note": "Fixed configuration evaluated on rolling windows. No parameter fitting is performed."}
