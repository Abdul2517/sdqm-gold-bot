"""
Event-driven backtester that uses the SAME strategy objects, risk sizing and daily-loss guard as the live code.

Timeline for every entry-timeframe bar i:
  1. the open position (if any) is managed with bar i
  2. the daily guard is updated with the worst equity of bar i (open exposure counts)
  3. the strategy sees only bars that were CLOSED by the end of bar i (no look-ahead)
  4. a signal is sized with plan_trade() and, if every rule passes, filled at the OPEN of bar i+1 (never at the signal bar)
Bars are bid prices. Buys fill at ask (open + that bar's spread). Sells fill at bid. Spread comes from the stored candles.
When stop and target are both inside one bar, the stop is assumed to hit first. Slippage is applied against you on
entries and stop exits, so realized losses can slightly exceed the planned 1%.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from ..indicators_tf import TF_SECONDS
from ..risk.daily import DailyLossGuard
from ..risk.rules import check_sl_modification
from ..risk.sizing import CostModel, Quote, SymbolSpec, plan_trade
from ..strategies.version_b import VERSION_B_MANAGEMENT, VERSION_B_SESSION
from .metrics import compute_metrics, session_of
from .reproducibility import config_hash, data_fingerprint


@dataclass
class BacktestConfig:
    version: str = "B"
    symbol: str = "XAUUSD"
    entry_tf: str = "M15"
    initial_equity: float = 10_000.0
    risk_pct: float = 1.0
    min_rr: float = 2.0
    daily_max_loss_pct: float = 2.0
    max_trades_per_day: int = 4
    day_reset_hour: int = 0
    slippage: float = 0.05
    commission_per_lot: float = 0.0
    fallback_spread_price: float = 0.30       # used only for bars whose stored spread is 0
    max_spread_price: Optional[float] = None  # no new trade when the decision bar's spread is wider than this
    breakeven_at_r: Optional[float] = None
    session: Optional[Tuple[int, int]] = None
    max_hold_bars: Optional[int] = None
    lookback_bars: int = 500
    warmup_bars: int = 100
    start: Optional[str] = None
    end: Optional[str] = None
    strategy_params: dict = field(default_factory=dict)

    @classmethod
    def for_version(cls, version: str, **kw) -> "BacktestConfig":
        base = {"version": version}
        if version in ("B", "B2"):   # experimental management and session window, exactly as documented for Version B
            base.update(breakeven_at_r=VERSION_B_MANAGEMENT["breakeven_at_r"], session=VERSION_B_SESSION)
        base.update(kw)
        return cls(**base)


@dataclass
class BacktestResult:
    run_id: str
    version: str
    status: str                       # completed | blocked
    config: dict
    fingerprint: str
    trades: pd.DataFrame
    equity: pd.DataFrame
    metrics: dict
    rejections: Dict[str, int] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    label: str = ""
    rejection_log: List[dict] = field(default_factory=list)   # which setups the risk rules refused, and why

    @property
    def experimental(self) -> bool:
        return self.version in ("B", "B2")


def _atr(h, l, c, n=14) -> np.ndarray:
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    return pd.Series(tr).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().to_numpy()


class Backtester:
    def __init__(self, strategy, data: Dict[str, pd.DataFrame], spec: SymbolSpec, config: BacktestConfig,
                 progress: Optional[Callable[[int, int], None]] = None):
        self.strategy, self.spec, self.cfg, self.progress = strategy, spec, config, progress
        self.data = {tf: df.sort_values("time").reset_index(drop=True) for tf, df in data.items()}
        if config.entry_tf not in self.data:
            raise ValueError(f"no {config.entry_tf} candles supplied")
        self.ends = {tf: (df["time"] + pd.Timedelta(seconds=TF_SECONDS[tf])).to_numpy() for tf, df in self.data.items()}

    # ---------- helpers ----------
    def _spread(self, spr_points: float) -> float:
        price = float(spr_points) * self.spec.point
        return price if price > 0 else self.cfg.fallback_spread_price

    def _slices(self, t_end: np.datetime64) -> Dict[str, pd.DataFrame]:
        out = {}
        need = set(self.strategy.required_timeframes()) | {self.cfg.entry_tf}
        for tf in need:
            if tf not in self.data:
                continue
            idx = int(np.searchsorted(self.ends[tf], t_end, side="right"))   # only bars closed by t_end
            out[tf] = self.data[tf].iloc[max(0, idx - self.cfg.lookback_bars):idx]
        return out

    def _money(self, side: str, entry: float, exit_: float, lots: float) -> float:
        move = (exit_ - entry) if side == "buy" else (entry - exit_)
        unit = self.spec.profit_per_price_unit_per_lot() if move > 0 else self.spec.loss_per_price_unit_per_lot()
        return move * unit * lots - self.cfg.commission_per_lot * lots

    # ---------- run ----------
    def run(self, label: str = "") -> BacktestResult:
        cfg, spec = self.cfg, self.spec
        e = self.data[cfg.entry_tf]
        o, h, l, c = (e[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        spr = e["spread"].to_numpy(dtype=float) if "spread" in e else np.zeros(len(e))
        times = e["time"]
        tf_td = pd.Timedelta(seconds=TF_SECONDS[cfg.entry_tf])
        atr = _atr(h, l, c)
        fingerprint = data_fingerprint(self.data)
        cfg_dict = dataclasses.asdict(cfg) | {"spec": dataclasses.asdict(spec)}
        run_id = config_hash(cfg_dict | {"fingerprint": fingerprint})

        start_i = max(cfg.warmup_bars, int(times.searchsorted(pd.Timestamp(cfg.start))) if cfg.start else 0)
        end_i = min(len(e) - 1, int(times.searchsorted(pd.Timestamp(cfg.end), side="right")) - 1) if cfg.end else len(e) - 1

        guard = DailyLossGuard(cfg.daily_max_loss_pct, reset_hour=cfg.day_reset_hour)
        costs = CostModel(cfg.slippage, cfg.commission_per_lot)
        balance, pos, seen = cfg.initial_equity, None, set()
        trades: List[dict] = []
        curve = [(times.iloc[min(start_i, len(e) - 1)], balance)]
        day_counts: Dict[str, int] = {}
        rejections: Dict[str, int] = {}
        rej_log: List[dict] = []
        notes: List[str] = []
        days = set()

        def close(pos_, j, price, reason):
            nonlocal balance
            pnl = self._money(pos_["side"], pos_["entry"], price, pos_["lots"])
            balance += pnl
            trades.append({"entry_time": times.iloc[pos_["open_idx"]], "exit_time": times.iloc[j] + (tf_td if reason == "end_of_data" else pd.Timedelta(0)),
                           "side": pos_["side"], "lots": pos_["lots"], "entry": pos_["entry"], "exit": price, "sl": pos_["sl_initial"],
                           "tp": pos_["tp"], "pnl": pnl, "r": pnl / pos_["risk_money"], "planned_rr": pos_["planned_rr"],
                           "exit_reason": reason, "session": pos_["session"], "vol_regime": pos_["vol_regime"],
                           "trend_regime": pos_["trend_regime"], "setup_id": pos_["setup_id"]})
            curve.append((trades[-1]["exit_time"], balance))

        for i in range(start_i, end_i + 1):
            if self.progress and (i - start_i) % 250 == 0:
                self.progress(i - start_i, end_i - start_i + 1)
            now = times.iloc[i] + tf_td
            days.add(times.iloc[i].date())
            # 1) manage the open position with this bar
            if pos is not None:
                s_ = self._spread(spr[i])
                exit_price, reason = self._exit_check(pos, o[i], h[i], l[i], s_, entry_bar=(i == pos["open_idx"]))
                if exit_price is None and cfg.max_hold_bars and i - pos["open_idx"] + 1 >= cfg.max_hold_bars:
                    exit_price, reason = (c[i] if pos["side"] == "buy" else c[i] + s_), "time"
                if exit_price is not None:
                    close(pos, i, exit_price, reason)
                    pos = None
                else:
                    worst = l[i] if pos["side"] == "buy" else h[i] + s_
                    guard.update(now, balance + self._money(pos["side"], pos["entry"], worst, pos["lots"]))
                    self._breakeven(pos, h[i], l[i], s_)
            if pos is None:
                guard.update(now, balance)
            if pos is not None or i >= end_i:
                continue

            # 2) decide at the close of bar i; the fill is at the open of bar i+1
            fill_t = times.iloc[i + 1]
            if cfg.session and not (cfg.session[0] <= fill_t.hour < cfg.session[1]):
                continue
            if cfg.max_spread_price is not None and self._spread(spr[i]) > cfg.max_spread_price + 1e-9:
                continue
            day = guard.trading_day(now)
            if day_counts.get(day, 0) >= cfg.max_trades_per_day or guard.locked:
                continue
            ev = self.strategy.evaluate(self._slices(now.to_datetime64()), frozenset(seen))
            if ev.status == "blocked":
                notes = ev.notes or notes
                return self._finish("blocked", run_id, cfg_dict, fingerprint, [], curve, days, rejections, notes, label, rej_log)
            if not ev.signals:
                continue
            sig = ev.signals[0]
            seen.add(sig.setup_id)
            q = Quote(bid=c[i], ask=c[i] + self._spread(spr[i]))
            plan = plan_trade(sig.side, q, sig.sl, sig.tp, balance, spec, cfg.risk_pct, cfg.min_rr, costs)
            if not plan.ok:
                rejections["plan_" + plan.code] = rejections.get("plan_" + plan.code, 0) + 1
                rej_log.append({"time": str(now), "side": sig.side, "setup_id": sig.setup_id, "code": plan.code, "reason": plan.reason})
                continue
            ok, why = guard.can_open(now, balance, plan.plan.risk_money)
            if not ok:
                rejections["daily_limit"] = rejections.get("daily_limit", 0) + 1
                continue
            s_next = self._spread(spr[i + 1])
            fill = o[i + 1] + s_next + cfg.slippage if sig.side == "buy" else o[i + 1] - cfg.slippage
            valid = (sig.sl < fill < sig.tp) if sig.side == "buy" else (sig.tp < fill < sig.sl)
            if not valid:
                rejections["gap_beyond_levels"] = rejections.get("gap_beyond_levels", 0) + 1
                continue
            day_counts[day] = day_counts.get(day, 0) + 1
            pos = {"side": sig.side, "lots": plan.plan.lots, "entry": fill, "sl": sig.sl, "sl_initial": sig.sl, "tp": sig.tp,
                   "planned_rr": plan.plan.reward_risk, "risk_money": plan.plan.risk_money, "open_idx": i + 1, "be_done": False,
                   "setup_id": sig.setup_id, "session": session_of(fill_t), **self._regimes(c, atr, i)}
        if pos is not None:
            close(pos, end_i, c[end_i] if pos["side"] == "buy" else c[end_i] + self._spread(spr[end_i]), "end_of_data")
        return self._finish("completed", run_id, cfg_dict, fingerprint, trades, curve, days, rejections, notes, label, rej_log)

    # ---------- pieces ----------
    def _exit_check(self, pos, o_, h_, l_, s_, entry_bar: bool = False):
        """Returns (exit_price, reason) or (None, None). Stops win ties. A gap through a level fills at the open.
        On the entry bar the open is the entry itself, so only the bar's range can trigger an exit."""
        slip, sl, tp = self.cfg.slippage, pos["sl"], pos["tp"]
        why = "sl" if sl == pos["sl_initial"] else "breakeven"
        if pos["side"] == "buy":
            if not entry_bar:
                if o_ >= tp:
                    return o_, "tp"
                if o_ <= sl:
                    return o_ - slip, why
            if l_ <= sl:
                return sl - slip, why
            if h_ >= tp:
                return tp, "tp"
        else:   # a sell closes at the ask: bid + spread
            if not entry_bar:
                if o_ + s_ <= tp:
                    return o_ + s_, "tp"
                if o_ + s_ >= sl:
                    return o_ + s_ + slip, why
            if h_ + s_ >= sl:
                return sl + slip, why
            if l_ + s_ <= tp:
                return tp, "tp"
        return None, None

    def _breakeven(self, pos, h_, l_, s_) -> None:
        be = self.cfg.breakeven_at_r
        if not be or pos["be_done"]:
            return
        r_dist = abs(pos["entry"] - pos["sl_initial"])
        hit = (h_ >= pos["entry"] + be * r_dist) if pos["side"] == "buy" else (l_ + s_ <= pos["entry"] - be * r_dist)
        if hit and check_sl_modification(pos["side"], pos["sl"], pos["entry"]) is None:
            pos["sl"], pos["be_done"] = pos["entry"], True

    def _regimes(self, c, atr, i) -> dict:
        """Reporting buckets from past data only: ATR percentile (volatility) and Kaufman efficiency ratio (trend)."""
        past = atr[max(0, i - 500):i]
        past = past[~np.isnan(past)]
        if len(past) < 50 or np.isnan(atr[i]):
            vol = "unknown"
        else:
            p = float((past < atr[i]).mean() * 100)
            vol = "low" if p < 33.3 else ("mid" if p < 66.7 else "high")
        trend = "unknown"
        if i >= 48:
            path = float(np.abs(np.diff(c[i - 48:i + 1])).sum())
            trend = "unknown" if path == 0 else ("trending" if abs(c[i] - c[i - 48]) / path >= 0.30 else "ranging")
        return {"vol_regime": vol, "trend_regime": trend}

    def _finish(self, status, run_id, cfg_dict, fingerprint, trades, curve, days, rejections, notes, label, rej_log=()) -> BacktestResult:
        tdf = pd.DataFrame(trades)
        edf = pd.DataFrame(curve, columns=["time", "equity"]) if status == "completed" else pd.DataFrame(columns=["time", "equity"])
        m = compute_metrics(tdf, edf, self.cfg.initial_equity, len(days)) if status == "completed" else {
            "trades": 0, "reliability": "Version blocked: no backtest was possible.", "initial_equity": self.cfg.initial_equity}
        return BacktestResult(run_id, self.cfg.version, status, cfg_dict, fingerprint, tdf, edf, m, dict(rejections), list(notes), label, list(rej_log))


def save_result(db, result: BacktestResult, label: Optional[str] = None) -> None:
    summary = dict(result.metrics) | {"rejections": result.rejections, "rejection_examples": result.rejection_log[:100]}
    note = " | ".join(result.notes)
    if result.experimental:
        note = (f"EXPERIMENTAL (Version {result.version}), simulated. " + note).strip()
    db.save_backtest(result.run_id, result.version, label or result.label, result.config, result.fingerprint, result.status,
                     summary, note, result.trades, result.equity)
