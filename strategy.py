"""
Supply/Demand + Quasimodo (QM) + divergence + Fibonacci retrace strategy.

All logic is written for the SELL case. The BUY case runs the same code on a mirrored
copy of the prices (every price negated, highs/lows swapped), so both sides always
behave identically.
"""
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from indicators import TF_SECONDS, atr, compute_indicator, swing_points

# Counts how far setups get through each filter (used by diagnose.py)
FUNNEL = Counter()


@dataclass
class Zone:
    kind: str            # "supply" or "demand" (in the frame being scanned)
    start_i: int
    end_i: int
    high: float
    low: float
    flipped: bool = False


@dataclass
class Signal:
    side: str
    entry: float
    sl: float
    tp: float
    rr: float
    setup_id: str
    zone_tf: str
    info: dict = field(default_factory=dict)


def mirror(df):
    m = df.copy()
    m["open"] = -df["open"]
    m["close"] = -df["close"]
    m["high"] = -df["low"]
    m["low"] = -df["high"]
    return m


def find_zones(df, cfg):
    """Runs of >= zone_min_candles solid same-colour candles. Green run = demand, red run = supply."""
    o, c, h, l = (df[k].values for k in ("open", "close", "high", "low"))
    rng = np.maximum(h - l, 1e-9)
    solid = (np.abs(c - o) / rng) >= cfg.solid_body_ratio
    color = np.sign(c - o)
    n = len(df)
    zones = []
    i = 0
    while i < n:
        if solid[i] and color[i] != 0:
            j = i
            while j + 1 < n and solid[j + 1] and color[j + 1] == color[i]:
                j += 1
            if j - i + 1 >= cfg.zone_min_candles:
                kind = "demand" if color[i] > 0 else "supply"
                z = Zone(kind, i, j, float(h[i:j + 1].max()), float(l[i:j + 1].min()))
                zones.append(z)
                if cfg.use_flipped_zones and j + 2 < n:
                    a, b = j + 1, j + 2
                    if kind == "demand" and color[a] > 0 and not solid[a] and color[b] < 0 and solid[b] and c[b] < z.low:
                        zones.append(Zone("supply", i, b, z.high, z.low, True))
                    if kind == "supply" and color[a] < 0 and not solid[a] and color[b] > 0 and solid[b] and c[b] > z.high:
                        zones.append(Zone("demand", i, b, z.high, z.low, True))
            i = j + 1
        else:
            i += 1
    return zones


def _window_val(df, ind, tf_sec, t0, t1, how):
    end = df["time"] + pd.Timedelta(seconds=tf_sec)
    m = ((df["time"] < t1) & (end > t0)).values
    v = ind[m]
    v = v[~np.isnan(v)]
    if len(v) == 0:
        return None
    return float(v.max() if how == "max" else v.min())


def check_divergence(data, cfg, s, ztf, H1, L1, H2, ind_cache):
    """Divergence on every configured timeframe (any one of them is enough). Sell frame, s=+1; buy frame, s=-1."""
    td = pd.Timedelta(seconds=TF_SECONDS[ztf])
    res = {}
    for tf in cfg.divergence_tfs:
        if tf not in data or tf not in ind_cache or len(data[tf]) < cfg.divergence_period * 3:
            continue
        df = data[tf]
        ind = s * ind_cache[tf]
        sec = TF_SECONDS[tf]

        def w(p, how):
            return _window_val(df, ind, sec, p["time"], p["time"] + td, how)

        v2 = w(H2, "max")
        ref = w(H1, "max") if cfg.divergence_mode == "classic" else w(L1, "min")
        res[tf] = bool(v2 is not None and ref is not None and v2 < ref)
    return res


def _sr_near(sw, z, tol):
    return any(p["type"] == "H" and p["i"] < z.start_i and z.low - tol <= p["price"] <= z.high + tol for p in sw)


def _scan_one(side, s, ztf, data, cfg, ind_cache, seen):
    dfz = data[ztf] if s == 1 else mirror(data[ztf])
    dfe = data[cfg.entry_tf] if s == 1 else mirror(data[cfg.entry_tf])
    if len(dfz) < 60 or len(dfe) < 30:
        return None, None
    atr_z = float(atr(dfz).iloc[-1])
    if not np.isfinite(atr_z) or atr_z <= 0:
        return None, None

    zsec = pd.Timedelta(seconds=TF_SECONDS[ztf])
    zones = find_zones(dfz, cfg)
    supply = [z for z in zones if z.kind == "supply"]
    demand = [z for z in zones if z.kind == "demand"]
    FUNNEL["01 scans"] += 1
    if supply:
        FUNNEL["02 scans with a supply zone"] += 1
    sw = swing_points(dfz, cfg.swing_lookback)
    hi, cl, times = dfz["high"].values, dfz["close"].values, dfz["time"]
    n = len(dfz)
    tol = cfg.qm_touch_tolerance_atr * atr_z
    sr_tol = cfg.sr_tolerance_atr * atr_z
    e = dfe.iloc[-1]

    checked = 0
    for k in range(len(sw) - 4, -1, -1):
        L0, H1, L1, H2 = sw[k:k + 4]
        if (L0["type"], H1["type"], L1["type"], H2["type"]) != ("L", "H", "L", "H"):
            continue
        # QM structure: higher low, then higher high
        if not (H2["price"] > H1["price"] and L1["price"] > L0["price"]):
            continue
        checked += 1
        if checked > 3:
            break
        FUNNEL["03 QM structure (higher low, then higher high)"] += 1

        # the break: first close below the higher-low (L1) after the higher-high, with H2 never exceeded
        brk = None
        for j in range(H2["i"] + 1, n):
            if hi[j] > H2["price"]:
                break
            if cl[j] < L1["price"]:
                brk = j
                break
        if brk is None or n - 1 - brk > cfg.max_bars_after_break:
            continue
        FUNNEL["04 closed below QM level (recent)"] += 1

        # the higher-high must happen at/through a supply zone that formed before it
        zone = None
        for z in reversed(supply):
            if (z.end_i < H2["i"] and H2["i"] - z.end_i <= cfg.zone_max_age_bars
                    and z.low - tol <= H2["price"] <= z.high + cfg.qm_zone_overshoot_atr * atr_z):
                if cfg.require_sr_near and not _sr_near(sw, z, sr_tol):
                    continue
                zone = z
                break
        if zone is None:
            continue
        FUNNEL["05 higher high sits in a valid zone"] += 1

        # entry-timeframe trigger: retrace back up to the QM level / fib zone, then a bearish rejection
        brk_end = times.iloc[brk] + zsec
        post = dfe[dfe["time"] >= H2["time"] + zsec]
        if post.empty or e["time"] < brk_end:
            continue
        if post["close"].max() > H2["price"]:
            continue
        bottom = float(post["low"].min())
        leg = H2["price"] - bottom
        if leg < cfg.min_leg_atr * atr_z:
            continue
        FUNNEL["06 entry bar after break, leg big enough"] += 1
        fib_lvl = bottom + cfg.fib_min * leg
        touched = e["high"] >= max(L1["price"] - tol, fib_lvl) and e["high"] < H2["price"]
        rejected = e["close"] < e["open"] and e["close"] <= L1["price"] + tol
        FUNNEL["07a price reached QM level / fib zone"] += int(bool(touched))
        FUNNEL["07b bearish rejection candle"] += int(bool(rejected))
        if not (touched and rejected):
            continue
        FUNNEL["07c both together (trigger)"] += 1

        # ---- everything below this line is a real, trigger-ready setup; skips are reported ----
        div = check_divergence(data, cfg, s, ztf, H1, L1, H2, ind_cache)
        info = {
            "zone": [round(s * zone.low, 2), round(s * zone.high, 2)] if s == 1 else [round(s * zone.high, 2), round(s * zone.low, 2)],
            "zone_flipped": zone.flipped,
            "qm_level": round(s * L1["price"], 2),
            "qm_extreme": round(s * H2["price"], 2),
            "prev_extreme": round(s * H1["price"], 2),
            "fib_min_level": round(s * fib_lvl, 2),
            "atr_zone_tf": round(atr_z, 2),
            "divergence": div,
        }
        if cfg.require_divergence and not any(div.values()):
            FUNNEL["08 stopped: no divergence"] += 1
            return None, "QM retrace reached but no divergence on " + ",".join(cfg.divergence_tfs)

        sl = H2["price"] + cfg.sl_buffer_atr * atr_z
        entry = float(e["close"])
        risk = sl - entry
        if risk <= 0:
            return None, "invalid stop distance"
        below = [z.high for z in demand if z.high < entry]
        if below:
            tp = max(below)
            rr = (entry - tp) / risk
            if rr < cfg.min_rr:
                FUNNEL["09 stopped: reward/risk too low"] += 1
                return None, f"nearest opposing zone only gives RR {rr:.2f} (< {cfg.min_rr})"
            info["tp_source"] = "opposing_zone"
        else:
            tp = entry - cfg.fallback_rr * risk
            rr = cfg.fallback_rr
            info["tp_source"] = "fallback_rr"

        sid = f"{side}-{ztf}-{H2['time']:%Y%m%d%H%M}-{L1['time']:%Y%m%d%H%M}"
        if sid in seen:
            FUNNEL["10 stopped: setup already traded"] += 1
            return None, "setup already traded"
        FUNNEL["11 SIGNAL"] += 1
        sig = Signal(side, s * entry, s * sl, s * tp, round(rr, 2), sid, ztf, info)
        return sig, "ok"
    return None, None


def scan(data, cfg, seen=frozenset()):
    """Returns a list of (Signal | None, note). Only trigger-ready setups produce entries."""
    ind_cache = {tf: compute_indicator(data[tf], cfg.divergence_indicator, cfg.divergence_period)
                 for tf in cfg.divergence_tfs if tf in data}
    results = []
    for side, s in (("sell", 1), ("buy", -1)):
        for ztf in cfg.zone_tfs:
            if ztf not in data or cfg.entry_tf not in data:
                continue
            sig, note = _scan_one(side, s, ztf, data, cfg, ind_cache, seen)
            if note:
                results.append((sig, f"{side} {ztf}: {note}"))
    return results
