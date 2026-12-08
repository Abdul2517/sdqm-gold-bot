"""Synthetic candle builders used by several test files. All data here is made up and only for tests."""
import numpy as np
import pandas as pd

from sdqm.indicators_tf import TF_SECONDS


def make_candles(n=300, tf="M15", start="2026-01-05 00:00", seed=1, base=4000.0, spread=20, step_vol=1.0):
    rng = np.random.default_rng(seed)
    t = pd.date_range(start, periods=n, freq=f"{TF_SECONDS[tf]}s")
    close = base + np.cumsum(rng.normal(0, step_vol, n))
    open_ = np.r_[base, close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.6, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.6, n)
    return pd.DataFrame({"time": t, "open": open_, "high": high, "low": low, "close": close,
                         "tick_volume": rng.integers(50, 500, n), "spread": spread, "real_volume": 0})


def resample(m15: pd.DataFrame, rule: str) -> pd.DataFrame:
    g = m15.set_index("time").resample(rule)
    out = pd.DataFrame({"open": g.open.first(), "high": g.high.max(), "low": g.low.min(), "close": g.close.last(),
                        "tick_volume": g.tick_volume.sum(), "spread": g.spread.max(), "real_volume": 0}).dropna()
    return out.reset_index()
