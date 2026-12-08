"""
Runs the strategies on live data, records what they find, and writes the status snapshot for the dashboard.

Without an engine it is OBSERVE-ONLY: it cannot place an order, whatever approvals exist.
With an engine (the `trade` command) every signal still has to pass the engine's approval and safety gates.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from ..audit import AuditLog
from ..db.database import Database
from ..risk.daily import DailyLossGuard
from ..risk.sizing import CostModel, plan_trade
from ..settings import Settings
from ..versions import load_json
from .status import write_status


class MonitorService:
    def __init__(self, broker, settings: Settings, db: Database, strategies: list, guard: DailyLossGuard, stop, audit: AuditLog,
                 store=None, connection=None, engine=None, entry_tf: str = "M15", bars: int = 500, dup=None):
        self.broker, self.settings, self.db, self.strategies = broker, settings, db, strategies
        self.guard, self.stop, self.audit, self.store = guard, stop, audit, store
        self.connection, self.engine, self.entry_tf, self.bars, self.dup = connection, engine, entry_tf, bars, dup
        self.last_bar, self.last_eval, self.last_error = None, {}, None
        self.guard.on_lock = self._on_lock

    @property
    def mode(self) -> str:
        return "trading (approval-gated demo execution)" if self.engine else "observe-only (no orders can be sent)"

    # ---------- records ----------
    def record_error(self, component: str, message: str) -> None:
        self.last_error = {"component": component, "message": message, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.db.record_error(component, message)
        self.audit.log("error", component=component, message=message)

    def _on_lock(self, event: dict) -> None:
        self.db.record_risk_event("daily_lock", event["day"], event)
        self.audit.log("daily_lock", **{k: v for k, v in event.items() if k != "type"})

    # ---------- one cycle ----------
    def cycle(self, force: bool = False) -> dict:
        connected = self.connection.ensure() if self.connection else self.broker.is_connected()
        if not connected:
            self.record_error("mt5", "connection lost and could not be restored")
            snap = self._snapshot(connected=False)
            write_status(self.settings.status_path, snap)
            return {"status": "disconnected"}

        acc, now = self.broker.account(), self.broker.server_time()
        daily = self.guard.update(now, acc.equity)
        self.db.upsert_daily_risk(daily["day"], daily["start_equity"], daily["loss_pct"], daily["locked"])
        if self.engine:
            self.engine.manage_positions()
            self.engine.sync_closed_trades(now - timedelta(days=3))

        latest = self.broker.rates(self.entry_tf, 2)
        evaluated = False
        if latest is not None and len(latest):
            bar_time = latest["time"].iloc[-1]
            if force or bar_time != self.last_bar:
                self.last_bar = bar_time
                self._evaluate()
                evaluated = True
        write_status(self.settings.status_path, self._snapshot(connected=True, acc=acc, now=now))
        return {"status": "ok", "evaluated": evaluated}

    def _evaluate(self) -> None:
        tfs = {self.entry_tf}
        for s in self.strategies:
            tfs |= set(s.required_timeframes())
        data: Dict[str, object] = {}
        for tf in tfs:
            df = self.broker.rates(tf, self.bars)
            if df is None or len(df) == 0:
                self.record_error("data", f"no {tf} candles available")   # a strategy that needs it reports itself as blocked
                continue
            data[tf] = df
            if self.store:
                self.store.upsert(tf, df, broker="MT5", server=getattr(self.broker, "server_name", ""))
        quote, spec, acc = self.broker.quote(), self.broker.symbol_spec(), self.broker.account()
        costs = CostModel(self.settings.slippage_estimate, self.settings.commission_per_lot)
        for s in self.strategies:
            if self.engine:
                seen = frozenset(self.dup.claimed) if self.dup else frozenset()
            else:
                seen = frozenset(r["setup_id"] for r in self.db.query("SELECT setup_id FROM signals WHERE version=?", (s.version,)))
            ev = s.evaluate(data, seen)
            self.last_eval[s.version] = {"status": ev.status, "notes": ev.notes[-5:], "unresolved": ev.unresolved,
                                         "signals": [{"setup_id": g.setup_id, "side": g.side, "sl": g.sl, "tp": g.tp} for g in ev.signals],
                                         "experimental": ev.experimental, "evaluated_at": str(self.broker.server_time())}
            for g in ev.signals:
                self.db.record_setup(g.version, self.settings.symbol, g.timeframe, g.side, g.setup_id, "detected", "", g.info)
                self.db.record_signal(g.version, g.side, g.entry_hint, g.sl, g.tp, g.setup_id, "detected", "not executed", g.info)
                plan = plan_trade(g.side, quote, g.sl, g.tp, acc.equity, spec, self.settings.risk_per_trade_pct,
                                  self.settings.min_reward_risk, costs)
                if not plan.ok:   # informational: would the risk rules accept it right now?
                    self.db.record_rejection(g.version, g.setup_id, "plan_" + plan.code, plan.reason)
                if self.engine:
                    outcome = self.engine.submit(g)
                    self.db.update_signal_status(g.version, g.setup_id, outcome.status, outcome.reason)
                else:
                    self.db.update_signal_status(g.version, g.setup_id, "detected_not_executed", "observe-only mode")

    # ---------- snapshot ----------
    def _snapshot(self, connected: bool, acc=None, now=None) -> dict:
        snap: dict = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": self.mode, "connected": connected,
                      "symbol": self.settings.symbol, "last_error": self.last_error, "entry_tf": self.entry_tf,
                      "emergency": {"active": self.stop.active(), "reason": self.stop.reason()}}
        conf, appr = load_json(self.settings.confirmations_path), load_json(self.settings.approvals_path)
        from ..versions import executable_versions
        allowed = executable_versions(conf, appr)
        snap["execution"] = {"allowed_versions": list(allowed), "live_trading": "disabled (not possible in this project)",
                             "message": ("demo execution approved for Version " + ", ".join(allowed)) if allowed else
                                        "demo execution is NOT approved: no orders will be sent"}
        snap["versions"] = {s.version: s.describe() for s in self.strategies}
        snap["last_evaluation"] = self.last_eval
        if connected and acc is not None:
            q = self.broker.quote()
            snap.update(account={"login": acc.login, "server": acc.server, "equity": acc.equity, "balance": acc.balance,
                                 "trade_mode": acc.trade_mode, "currency": acc.currency},
                        quote={"bid": q.bid, "ask": q.ask, "spread": round(q.spread, 3)}, server_time=str(now),
                        daily=self.guard.status(acc.equity),
                        positions=[{"ticket": p.ticket, "side": p.side, "lots": p.volume, "entry": p.price_open, "sl": p.sl, "tp": p.tp,
                                    "profit": p.profit} for p in self.broker.positions()],
                        last_bar=str(self.last_bar))
        return snap
