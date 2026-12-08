"""
The execution engine: the only place that sends orders. Every order passes the same gates, in this order:
approval, emergency stop, connection, demo account, sizing and costs, risk rules, order validation, duplicate guard,
the order itself, and a read-back check that the position really has its stop-loss and take-profit.

Demo execution is OFF unless confirmations/approvals.json says so for that version AND that version's rules are confirmed.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from ..audit import AuditLog
from ..db.database import Database
from ..risk.daily import DailyLossGuard
from ..risk.rules import Violation, check_sl_modification, pre_trade_violations
from ..risk.sizing import CostModel, PlanResult, plan_trade
from ..settings import Settings
from ..strategies.base import StrategySignal
from ..strategies.version_b import VERSION_B_MANAGEMENT, VERSION_B_SESSION
from ..versions import executable_versions, load_json
from .safety import (ConnectionMonitor, DemoGuard, DuplicateGuard, EmergencyStop, LiveAccountError, OrderRequest,
                     validate_order, verify_position_levels)

# Trading window per version, in BROKER SERVER hours. Version A has none yet (open item U15).
SESSIONS = {"B": VERSION_B_SESSION, "B2": VERSION_B_SESSION}
AMBIGUOUS_RETCODES = {-3}   # no answer from the broker: the order may or may not exist, so the duplicate claim is kept


@dataclass
class ExecutionOutcome:
    status: str             # blocked | rejected | failed | filled | protected_close
    reason: str = ""
    ticket: Optional[int] = None
    plan: Optional[object] = None
    violations: List[Violation] = field(default_factory=list)


class TradeStateStore:
    """Open-trade bookkeeping that survives a restart (JSON file)."""

    def __init__(self, path: Optional[str] = None):
        self.path, self.data = path, {"open": {}, "recorded_deals": []}
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        if not self.path:
            return
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, default=str)
        os.replace(tmp, self.path)

    def open_trade(self, ticket: int, meta: dict) -> None:
        self.data["open"][str(ticket)] = meta
        self.save()

    def get(self, ticket: int) -> Optional[dict]:
        return self.data["open"].get(str(ticket))

    def close_trade(self, ticket: int) -> Optional[dict]:
        meta = self.data["open"].pop(str(ticket), None)
        self.save()
        return meta

    def mark_recorded(self, deal_ticket: int) -> bool:
        if deal_ticket in self.data["recorded_deals"]:
            return False
        self.data["recorded_deals"] = (self.data["recorded_deals"] + [deal_ticket])[-1000:]
        self.save()
        return True


class ExecutionEngine:
    def __init__(self, broker, settings: Settings, guard: DailyLossGuard, stop: EmergencyStop, dup: DuplicateGuard,
                 audit: AuditLog, db: Optional[Database] = None, state: Optional[TradeStateStore] = None,
                 monitor: Optional[ConnectionMonitor] = None,
                 confirmations_loader: Optional[Callable[[], Mapping]] = None,
                 approvals_loader: Optional[Callable[[], Mapping]] = None):
        self.broker, self.settings, self.guard, self.stop, self.dup, self.audit = broker, settings, guard, stop, dup, audit
        self.db, self.state, self.monitor = db, state or TradeStateStore(), monitor
        self._load_conf = confirmations_loader or (lambda: load_json(settings.confirmations_path))
        self._load_appr = approvals_loader or (lambda: load_json(settings.approvals_path))

    # ---------- permissions ----------
    def allowed_versions(self) -> Tuple[str, ...]:
        return executable_versions(self._load_conf(), self._load_appr())

    # ---------- helpers ----------
    def _reject(self, status: str, reason: str, sig: StrategySignal, code: str, violations=None, plan=None, is_test=False) -> ExecutionOutcome:
        self.audit.log("order_rejected" if status != "blocked" else "order_blocked", version=sig.version, setup_id=sig.setup_id,
                       code=code, reason=reason)
        if self.db:
            self.db.record_rejection(sig.version, sig.setup_id, code, reason)
        return ExecutionOutcome(status, reason, None, plan, violations or [])

    # ---------- the order path ----------
    def submit(self, sig: StrategySignal, is_test: bool = False) -> ExecutionOutcome:
        s = self.settings
        self.audit.log("order_attempt", version=sig.version, setup_id=sig.setup_id, side=sig.side, is_test=is_test)

        if self.stop.active():
            return self._reject("blocked", f"emergency stop is active ({self.stop.reason()})", sig, "emergency_stop")
        allowed = self.allowed_versions()
        if sig.version not in allowed:
            return self._reject("blocked", f"demo execution is not approved for Version {sig.version}", sig, "not_approved")
        ok_conn = self.monitor.ensure() if self.monitor else self.broker.is_connected()
        if not ok_conn:
            return self._reject("blocked", "no connection to MT5", sig, "no_connection")

        try:
            acc = self.broker.account()
            DemoGuard.assert_demo(acc.trade_mode)
        except LiveAccountError as exc:
            self.stop.trigger("live account detected")
            return self._reject("blocked", str(exc), sig, "not_demo")

        now, equity = self.broker.server_time(), acc.equity
        quote, spec = self.broker.quote(), self.broker.symbol_spec()
        # operating gates (the same limits the backtests apply)
        session = SESSIONS.get(sig.version)
        if not is_test and session and not (session[0] <= now.hour < session[1]):
            return self._reject("blocked", f"outside the trading window {session[0]:02d}:00 to {session[1]:02d}:00 broker time (now {now:%H:%M})",
                                sig, "outside_session")
        if quote.spread > s.max_spread_price + 1e-9:     # tolerance: ask minus bid carries floating-point noise
            return self._reject("blocked", f"the spread {quote.spread:.3f} is wider than the limit {s.max_spread_price}", sig, "spread_too_wide")
        if not is_test and self.guard.trades_today(now) >= s.max_trades_per_day:
            return self._reject("blocked", f"the daily limit of {s.max_trades_per_day} trades has been reached", sig, "daily_trade_cap")
        costs = CostModel(s.slippage_estimate, s.commission_per_lot)
        plan = plan_trade(sig.side, quote, sig.sl, sig.tp, equity, spec, s.risk_per_trade_pct, s.min_reward_risk, costs)
        status = self.guard.update(now, equity)
        if self.db:
            self.db.upsert_daily_risk(status["day"], status["start_equity"], status["loss_pct"], status["locked"])
        allows = self.guard.can_open(now, equity, plan.plan.risk_money if plan.ok else 0.0)
        violations = pre_trade_violations(plan_result=plan, open_positions=len(self.broker.positions()), guard_allows=allows,
                                          emergency_active=False, demo_ok=True, version_allowed=True, equity=equity,
                                          risk_pct=s.risk_per_trade_pct)
        if violations:
            first = violations[0]
            for v in violations:
                if self.db:
                    self.db.record_rejection(sig.version, sig.setup_id, v.code, v.message)
            self.audit.log("order_rejected", version=sig.version, setup_id=sig.setup_id, violations=[v.code for v in violations])
            return ExecutionOutcome("rejected", first.message, None, plan, violations)

        p = plan.plan
        req = OrderRequest(getattr(self.broker, "symbol", s.symbol), sig.side, p.lots, p.entry, p.sl, p.tp, sig.setup_id,
                           sig.version, s.magic)
        problems = validate_order(req, spec, quote, req.symbol, allowed_versions=allowed)
        if problems:
            return self._reject("rejected", "; ".join(problems), sig, "invalid_order", plan=plan)

        if self.stop.active():   # checked again immediately before sending
            return self._reject("blocked", "emergency stop is active", sig, "emergency_stop", plan=plan)
        if not self.dup.claim(sig.setup_id):
            return self._reject("blocked", "duplicate setup or an order was sent moments ago", sig, "duplicate", plan=plan)

        result = self.broker.send_market_order(sig.side, p.lots, p.sl, p.tp, comment=f"SDQM-{sig.version}")
        if not result.ok:
            if result.retcode not in AMBIGUOUS_RETCODES:
                self.dup.release(sig.setup_id)
            self.audit.log("order_failed", version=sig.version, setup_id=sig.setup_id, retcode=result.retcode, comment=result.comment)
            if self.db:
                self.db.record_order(sig.version, sig.setup_id, sig.side, p.lots, p.entry, p.sl, p.tp, "failed", result.retcode,
                                     None, is_test)
                self.db.record_error("execution", f"order failed ({result.retcode}) {result.comment}", {"setup_id": sig.setup_id})
            return ExecutionOutcome("failed", f"broker refused the order ({result.retcode}): {result.comment}", None, plan)

        return self._after_fill(sig, plan, result, is_test)

    def _after_fill(self, sig: StrategySignal, plan: PlanResult, result, is_test: bool) -> ExecutionOutcome:
        p, ticket = plan.plan, result.ticket

        def read_back() -> Optional[dict]:
            for pos in self.broker.positions():
                if pos.ticket == ticket:
                    return {"sl": pos.sl, "tp": pos.tp}
            return None

        issues = verify_position_levels(p.sl, p.tp, read_back())
        if issues:
            self.audit.log("levels_missing_after_fill", version=sig.version, ticket=ticket, issues=issues)
            self.broker.modify_levels(ticket, p.sl, p.tp)
            issues = verify_position_levels(p.sl, p.tp, read_back())
        if issues:   # a position without its stop-loss and take-profit must not exist
            self.broker.close_position(ticket)
            self.stop.trigger("a position opened without a valid SL/TP and was closed")
            if self.db:
                self.db.record_error("execution", "position had no valid SL/TP after the fill and was closed", {"ticket": ticket, "issues": issues})
                self.db.record_order(sig.version, sig.setup_id, sig.side, p.lots, p.entry, p.sl, p.tp, "protective_close", result.retcode, ticket, is_test)
            self.audit.log("protective_close", version=sig.version, ticket=ticket, issues=issues)
            return ExecutionOutcome("protected_close", "SL/TP could not be verified; the position was closed and the emergency stop set", ticket, plan)

        self.state.open_trade(ticket, {"version": sig.version, "setup_id": sig.setup_id, "side": sig.side, "lots": p.lots,
                                       "entry": result.price or p.entry, "sl": p.sl, "tp": p.tp, "risk_money": p.risk_money,
                                       "opened_at": str(self.broker.server_time()), "be_done": False, "is_test": is_test})
        if self.db:
            self.db.record_order(sig.version, sig.setup_id, sig.side, p.lots, result.price or p.entry, p.sl, p.tp, "filled",
                                 result.retcode, ticket, is_test, {"risk_money": p.risk_money, "reward_risk": p.reward_risk})
        if not is_test:
            self.guard.note_trade_opened()
        self.audit.log("order_executed", version=sig.version, setup_id=sig.setup_id, ticket=ticket, lots=p.lots, sl=p.sl, tp=p.tp,
                       risk_money=round(p.risk_money, 2), is_test=is_test)
        return ExecutionOutcome("filled", "", ticket, plan)

    # ---------- after the order ----------
    def manage_positions(self) -> List[str]:
        """Version B's experimental breakeven. A stop may be tightened, never widened or removed."""
        actions = []
        for pos in self.broker.positions():
            meta = self.state.get(pos.ticket)
            if not meta or meta.get("be_done") or meta["version"] not in ("B", "B2"):
                continue
            be = VERSION_B_MANAGEMENT.get("breakeven_at_r")
            r_dist = abs(meta["entry"] - meta["sl"])
            q = self.broker.quote()
            gain = (q.bid - meta["entry"]) if pos.side == "buy" else (meta["entry"] - q.ask)
            if be and r_dist > 0 and gain >= be * r_dist:
                new_sl = meta["entry"]
                v = check_sl_modification(pos.side, pos.sl, new_sl)
                if v:
                    self.audit.log("sl_change_refused", ticket=pos.ticket, code=v.code)
                    continue
                if self.broker.modify_levels(pos.ticket, new_sl, pos.tp):
                    meta["be_done"] = True
                    self.state.save()
                    actions.append(f"breakeven on {pos.ticket}")
                    self.audit.log("breakeven_set", ticket=pos.ticket, sl=new_sl)
        return actions

    def sync_closed_trades(self, since: datetime) -> int:
        """Moves finished trades into the database. Test trades are flagged so they never count as performance."""
        n = 0
        for d in self.broker.deals_since(since):
            if not self.state.mark_recorded(d["ticket"]):
                continue
            meta = self.state.close_trade(d["position_id"]) or {}
            risk = meta.get("risk_money")
            if self.db:
                self.db.record_trade(ticket=d["position_id"], version=meta.get("version"), close_time=str(d["time"]),
                                     side=meta.get("side"), lots=meta.get("lots"), entry=meta.get("entry"), exit=d["price"],
                                     sl=meta.get("sl"), tp=meta.get("tp"), profit=d["profit"], risk_money=risk,
                                     r_multiple=(d["profit"] / risk) if risk else None, is_test=meta.get("is_test", False),
                                     open_time=meta.get("opened_at"), source="actual")
            self.audit.log("trade_closed", version=meta.get("version", ""), ticket=d["position_id"], profit=d["profit"])
            n += 1
        return n
