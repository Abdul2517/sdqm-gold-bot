"""
Read-only explanation of WHY setups were refused by the risk rules. It re-runs the backtest unchanged (same strategy, same
settings, same data) while a recorder watches, then rebuilds every number behind each refusal: where the target came from,
which opposing zones existed, and exactly how much spread, slippage and commission took off the reward/risk ratio.
Nothing here changes a strategy, a risk setting or the 1:2 rule.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

import pandas as pd

from ..indicators_tf import TF_SECONDS
from ..risk.sizing import CostModel, Quote, SymbolSpec, plan_trade
from .engine import BacktestConfig, BacktestResult, Backtester

ZONE_TFS = ("H1", "H4")


def _legacy():
    import strategy as legacy_strategy
    return legacy_strategy


class Recorder:
    """Wraps a strategy and remembers, for each signal it emits, the opposing zones visible at that moment. It changes nothing."""

    def __init__(self, inner):
        self.inner, self.records, self.discarded = inner, {}, []
        self.version, self.experimental = inner.version, inner.experimental
        self._seen_discards = set()

    def required_timeframes(self):
        return self.inner.required_timeframes()

    def describe(self):
        return self.inner.describe()

    def evaluate(self, data, seen=frozenset()):
        ev = self.inner.evaluate(data, seen)
        for note in ev.notes:       # setups the strategy itself dropped because the nearest opposing zone was too close
            m = re.search(r"nearest opposing zone only gives RR (-?[0-9.]+)", note)
            if m and (note not in self._seen_discards):
                self._seen_discards.add(note)
                entry_tf = self.inner.config.entry_tf
                when = data[entry_tf]["time"].iloc[-1] + pd.Timedelta(seconds=TF_SECONDS[entry_tf])
                self.discarded.append({"decision_time": str(when), "setup": note.split(":")[0], "gross_rr": float(m.group(1)), "note": note})
        for sig in ev.signals:
            if sig.setup_id not in self.records:
                self.records[sig.setup_id] = {"signal": sig, "zones": self._zones(data, sig)}
        return ev

    def _zones(self, data: Dict[str, pd.DataFrame], sig) -> Dict[str, dict]:
        legacy, cfg = _legacy(), self.inner.config
        s = 1 if sig.side == "sell" else -1                       # buys run on a mirrored copy of the prices
        out = {}
        for tf in ZONE_TFS:
            if tf not in data:
                continue
            dfz = data[tf] if s == 1 else legacy.mirror(data[tf])
            opposing = [z for z in legacy.find_zones(dfz, cfg) if z.kind == "demand"]   # the zones a SELL aims at
            entry_m = s * sig.entry_hint
            below = [z for z in opposing if z.high < entry_m]
            nearest = max((z.high for z in below), default=None)
            out[tf] = {"bars_available": len(data[tf]), "opposing_total": len(opposing), "opposing_before_entry": len(below),
                       "nearest_edge": None if nearest is None else s * nearest}
        return out


def breakdown(side: str, bid: float, ask: float, sl: float, tp: float, entry_hint: float, spec: SymbolSpec,
              slippage: float, commission_per_lot: float, min_rr: float) -> dict:
    """Every number behind a reward/risk ratio, unrounded. Mirrors plan_trade() step by step (a test keeps them in agreement)."""
    entry = ask if side == "buy" else bid
    raw_risk, raw_reward = abs(entry_hint - sl), abs(tp - entry_hint)
    sl_dist, tp_dist = abs(entry - sl), abs(tp - entry)
    loss_unit, profit_unit = spec.loss_per_price_unit_per_lot(), spec.profit_per_price_unit_per_lot()
    loss_per_lot = (sl_dist + slippage) * loss_unit + commission_per_lot
    reward_per_lot = tp_dist * profit_unit - commission_per_lot
    raw_rr = raw_reward / raw_risk
    rr_spread = tp_dist / sl_dist
    rr_slip = tp_dist * profit_unit / ((sl_dist + slippage) * loss_unit)
    final = reward_per_lot / loss_per_lot
    needed_tp_dist = (min_rr * loss_per_lot + commission_per_lot) / profit_unit
    return {"entry_used": entry, "raw_risk": raw_risk, "raw_reward": raw_reward, "raw_rr": raw_rr, "sl_dist": sl_dist, "tp_dist": tp_dist,
            "rr_after_spread": rr_spread, "rr_after_slippage": rr_slip, "final_rr": final, "loss_per_lot": loss_per_lot,
            "reward_per_lot": reward_per_lot, "rr_lost_to_spread": raw_rr - rr_spread, "rr_lost_to_slippage": rr_spread - rr_slip,
            "rr_lost_to_commission": rr_slip - final, "shortfall_to_min": min_rr - final, "tp_dist_needed_for_min": needed_tp_dist,
            "extra_tp_dist_needed": needed_tp_dist - tp_dist,
            "spread_cost_per_lot": (ask - bid) * loss_unit, "slippage_cost_per_lot": slippage * loss_unit, "commission_cost_per_lot": commission_per_lot}


def explain_rejections(strategy, data: Dict[str, pd.DataFrame], spec: SymbolSpec, cfg: BacktestConfig,
                       progress=None) -> Tuple[BacktestResult, pd.DataFrame]:
    rec = Recorder(strategy)
    res = Backtester(rec, data, spec, cfg, progress).run("explain rejections")
    entry_df = data[cfg.entry_tf].drop_duplicates("time").set_index("time")
    td = pd.Timedelta(seconds=TF_SECONDS[cfg.entry_tf])
    strat_min_rr = getattr(getattr(strategy, "config", None), "min_rr", None)
    rows: List[dict] = []
    for n, r in enumerate(res.rejection_log, 1):
        rec_i = rec.records[r["setup_id"]]
        sig = rec_i["signal"]
        bar = entry_df.loc[pd.Timestamp(r["time"]) - td]           # the bar whose close the decision was made on
        spread = float(bar["spread"]) * spec.point if float(bar["spread"]) > 0 else cfg.fallback_spread_price
        bid, ask = float(bar["close"]), float(bar["close"]) + spread
        b = breakdown(sig.side, bid, ask, sig.sl, sig.tp, sig.entry_hint, spec, cfg.slippage, cfg.commission_per_lot, cfg.min_rr)
        row = {"n": n, "decision_time": r["time"], "side": sig.side, "zone_tf": sig.timeframe, "setup_id": sig.setup_id,
               "refused_for": r["code"], "tp_source": sig.info.get("tp_source"), "bid": bid, "ask": ask, "spread": ask - bid,
               "sl": sig.sl, "tp": sig.tp, "entry_hint": sig.entry_hint, **b,
               "slippage": cfg.slippage, "commission_per_lot": cfg.commission_per_lot}
        for tf in ZONE_TFS:
            z = rec_i["zones"].get(tf)
            if not z:
                continue
            row[f"{tf}_bars"], row[f"{tf}_opposing_total"], row[f"{tf}_opposing_before_entry"] = z["bars_available"], z["opposing_total"], z["opposing_before_entry"]
            row[f"{tf}_nearest_edge"] = z["nearest_edge"]
            if z["nearest_edge"] is not None:
                gross = abs(sig.entry_hint - z["nearest_edge"]) / b["raw_risk"]
                net = breakdown(sig.side, bid, ask, sig.sl, z["nearest_edge"], sig.entry_hint, spec, cfg.slippage, cfg.commission_per_lot, cfg.min_rr)
                row[f"{tf}_gross_rr_if_target"], row[f"{tf}_net_rr_if_target"] = gross, net["final_rr"]
                row[f"{tf}_strategy_would_accept"] = strat_min_rr is not None and gross >= strat_min_rr
        official = plan_trade(sig.side, Quote(bid, ask), sig.sl, sig.tp, cfg.initial_equity, spec, cfg.risk_pct, cfg.min_rr,
                              CostModel(cfg.slippage, cfg.commission_per_lot))
        row["official_verdict"] = official.reason or "accepted"
        rows.append(row)
    res.discarded = pd.DataFrame(rec.discarded, columns=["decision_time", "setup", "gross_rr", "note"])
    return res, pd.DataFrame(rows)


def format_discards(discarded: pd.DataFrame, strategy_min_rr: float, limit: int = 15) -> str:
    if discarded is None or discarded.empty:
        return f"No setup was dropped by the strategy for having its nearest opposing zone closer than {strategy_min_rr:g}R."
    d = discarded["gross_rr"]
    lines = [f"Setups the strategy dropped BEFORE the risk rules because the nearest opposing zone gave under {strategy_min_rr:g}R: "
             f"{len(d)} distinct (reward/risk to that zone: lowest {d.min():.2f}, median {d.median():.2f}, highest {d.max():.2f})"]
    lines += [f"    {r.decision_time}  {r.setup:<8} nearest opposing zone gives {r.gross_rr:.2f}R" for r in discarded.head(limit).itertuples()]
    if len(d) > limit:
        lines.append(f"    ... and {len(d) - limit} more")
    return "\n".join(lines)


def format_explanation(df: pd.DataFrame, min_rr: float) -> str:
    if df.empty:
        return "No setup was refused by the risk rules in this period."
    out = []
    for _, r in df.iterrows():
        f = lambda v: f"{v:.10f}"
        out += [f"#{int(r['n'])}  {r['decision_time']}  {r['side'].upper()}  zone TF {r['zone_tf']}   target from: {r['tp_source']}   refused for: {r['refused_for']}",
                f"    quote  bid {r['bid']:.3f}  ask {r['ask']:.3f}  spread {f(r['spread'])}",
                f"    levels strategy entry {r['entry_hint']:.3f}  stop {r['sl']:.3f}  target {r['tp']:.3f}   entered at {r['entry_used']:.3f} ({'ask' if r['side'] == 'buy' else 'bid'})",
                f"    reward/risk  as built by the strategy {f(r['raw_rr'])}",
                f"                 after spread            {f(r['rr_after_spread'])}   (spread took {f(r['rr_lost_to_spread'])})",
                f"                 after slippage {r['slippage']:g}    {f(r['rr_after_slippage'])}   (slippage took {f(r['rr_lost_to_slippage'])})",
                f"                 after commission {r['commission_per_lot']:g}  {f(r['final_rr'])}   (commission took {f(r['rr_lost_to_commission'])})",
                f"    needed {min_rr:g}, short by {f(r['shortfall_to_min'])}; the target would have to be {r['extra_tp_dist_needed']:.4f} further away",
                f"    per 1.0 lot: loss if stopped {r['loss_per_lot']:.4f}  reward at target {r['reward_per_lot']:.4f}   "
                f"(spread {r['spread_cost_per_lot']:.2f}, slippage {r['slippage_cost_per_lot']:.2f}, commission {r['commission_cost_per_lot']:.2f} included in the loss side)"]
        for tf in ZONE_TFS:
            if f"{tf}_opposing_total" not in r or pd.isna(r.get(f"{tf}_opposing_total")):
                continue
            nearest = r.get(f"{tf}_nearest_edge")
            line = f"    opposing zones on {tf}: {int(r[f'{tf}_opposing_total'])} found in the last {int(r[f'{tf}_bars'])} bars, {int(r[f'{tf}_opposing_before_entry'])} beyond the entry"
            if pd.notna(nearest):
                line += (f"; nearest edge {nearest:.3f} would give strategy RR {r[f'{tf}_gross_rr_if_target']:.4f} "
                         f"({'accepted' if r[f'{tf}_strategy_would_accept'] else 'refused'} by the strategy), {r[f'{tf}_net_rr_if_target']:.4f} after costs")
            out.append(line)
        out.append("")
    return "\n".join(out)
