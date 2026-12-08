"""A hand-built gold chart with one clean supply-zone QM sell setup (synthetic, used only by tests)."""
import pandas as pd

T0 = pd.Timestamp("2026-01-05 00:00")


def seg(rows, start, end, n, wick):
    p = rows[-1][3] if rows else start
    for k in range(1, n + 1):
        c = start + (end - start) * k / n
        rows.append((p, max(p, c) + wick, min(p, c) - wick, c))
        p = c


def to_df(rows, tf_sec=3600):
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    df["time"] = [T0 + pd.Timedelta(seconds=tf_sec * i) for i in range(len(df))]
    df["tick_volume"] = 100
    return df


def build_sell_scenario():
    r = []
    for k in range(40):                                   # warm-up noise
        c = 2000.5 if k % 2 == 0 else 1999.5
        p = r[-1][3] if r else 2000
        r.append((p, max(p, c) + 0.8, min(p, c) - 0.8, c))
    seg(r, 2000, 2012, 8, 1.5)                            # rally to resistance (~2013.5)
    for k in range(4):                                    # supply zone: 4 solid red candles
        p = r[-1][3]
        r.append((p, p + 0.15, p - 3 - 0.15, p - 3))
    seg(r, 2000, 2008, 6, 1.5)                            # H1 (previous high)
    seg(r, 2008, 2003, 5, 1.5)                            # L1 (higher low)
    seg(r, 2003, 2014, 7, 1.5)                            # H2 (higher high, into the zone)
    seg(r, 2014, 1998, 5, 1.0)                            # drop, breaks L1
    seg(r, 1998, 2005.2, 4, 0.5)                          # retrace up
    p = r[-1][3]
    r.append((p, 2006.8, 2002.0, 2002.4))                 # bearish rejection at the QM level
    return r
