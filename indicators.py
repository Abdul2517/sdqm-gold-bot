import numpy as np
import pandas as pd

TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


def atr(df, n=14):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    out = out.where(dn != 0, 100.0)
    out[up.isna()] = np.nan
    return out


def mfi(df, n=14):
    tp = (df["high"] + df["low"] + df["close"]) / 3
    raw = tp * df["tick_volume"]
    d = tp.diff()
    pos = raw.where(d > 0, 0.0).rolling(n).sum()
    neg = raw.where(d < 0, 0.0).rolling(n).sum()
    out = 100 - 100 / (1 + pos / neg.replace(0, np.nan))
    out = out.where(neg != 0, 100.0)
    out[pos.isna()] = np.nan
    return out


def compute_indicator(df, name="rsi", period=14):
    if name == "mfi":
        return mfi(df, period).values
    return rsi(df["close"], period).values


def swing_points(df, n=3):
    """Confirmed swing highs/lows, forced to alternate H/L (keeps the more extreme of consecutive same-type)."""
    h = df["high"].values
    l = df["low"].values
    t = df["time"].values
    pts = []
    for i in range(n, len(df) - n):
        is_h = h[i] > h[i - n:i].max() and h[i] >= h[i + 1:i + n + 1].max()
        is_l = l[i] < l[i - n:i].min() and l[i] <= l[i + 1:i + n + 1].min()
        if is_h == is_l:
            continue
        pts.append({"i": i, "time": pd.Timestamp(t[i]), "type": "H" if is_h else "L",
                    "price": float(h[i] if is_h else l[i])})
    out = []
    for p in pts:
        if out and out[-1]["type"] == p["type"]:
            better = p["price"] > out[-1]["price"] if p["type"] == "H" else p["price"] < out[-1]["price"]
            if better:
                out[-1] = p
        else:
            out.append(p)
    return out
