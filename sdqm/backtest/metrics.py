"""Performance statistics. Nothing is invented: with no trades the answer is "no trades"."""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

SESSIONS = (("Asia (00-07)", 0, 7), ("London (07-13)", 7, 13), ("New York (13-20)", 13, 20), ("Late (20-24)", 20, 24))


def session_of(ts: pd.Timestamp) -> str:
    """Reporting buckets only (broker server time). They are not trading rules."""
    for name, a, b in SESSIONS:
        if a <= ts.hour < b:
            return name
    return "Late (20-24)"


def reliability_note(n_trades: int) -> str:
    if n_trades == 0:
        return "No trades. Nothing can be concluded."
    if n_trades < 30:
        return f"Only {n_trades} trades: not statistically reliable."
    if n_trades < 100:
        return f"{n_trades} trades: indicative only. Treat the numbers with caution."
    return f"{n_trades} trades: a reasonable sample, but still a single historical period."


def _group(df: pd.DataFrame, col: str) -> Dict[str, dict]:
    out = {}
    for key, g in df.groupby(col):
        wins = g[g["pnl"] > 0]["pnl"].sum()
        loss = -g[g["pnl"] < 0]["pnl"].sum()
        out[str(key)] = {"trades": int(len(g)), "win_rate_pct": round(float((g["pnl"] > 0).mean() * 100), 1),
                         "net": round(float(g["pnl"].sum()), 2), "profit_factor": round(float(wins / loss), 2) if loss else None,
                         "avg_r": round(float(g["r"].mean()), 3)}
    return out


def compute_metrics(trades: pd.DataFrame, equity_curve: pd.DataFrame, initial_equity: float, trading_days: int) -> dict:
    n = len(trades)
    m: dict = {"trades": n, "reliability": reliability_note(n), "initial_equity": initial_equity, "trading_days": trading_days}
    if n == 0:
        m.update(wins=0, losses=0, win_rate_pct=None, profit_factor=None, net_pnl=0.0, max_drawdown_pct=0.0,
                 avg_reward_risk=None, expectancy_r=None, expectancy_money=None, avg_trades_per_day=0.0,
                 by_session={}, by_vol_regime={}, by_trend_regime={})
        return m
    pnl = trades["pnl"]
    wins, losses = int((pnl > 0).sum()), int((pnl < 0).sum())
    gross_win, gross_loss = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    eq = equity_curve["equity"].to_numpy(dtype=float) if len(equity_curve) else np.array([initial_equity])
    peak = np.maximum.accumulate(eq)
    m.update(
        wins=wins, losses=losses, win_rate_pct=round(wins / n * 100, 1),
        profit_factor=round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        net_pnl=round(float(pnl.sum()), 2), net_return_pct=round(float(pnl.sum()) / initial_equity * 100, 2),
        max_drawdown_pct=round(float(((peak - eq) / peak).max() * 100), 2),
        avg_win=round(gross_win / wins, 2) if wins else None, avg_loss=round(-gross_loss / losses, 2) if losses else None,
        avg_reward_risk=round(float(trades["planned_rr"].mean()), 2) if "planned_rr" in trades else None,
        avg_realized_r=round(float(trades["r"].mean()), 3), expectancy_r=round(float(trades["r"].mean()), 3),
        expectancy_money=round(float(pnl.mean()), 2),
        avg_trades_per_day=round(n / trading_days, 3) if trading_days else None,
        by_session=_group(trades, "session"), by_vol_regime=_group(trades, "vol_regime"), by_trend_regime=_group(trades, "trend_regime"))
    return m
