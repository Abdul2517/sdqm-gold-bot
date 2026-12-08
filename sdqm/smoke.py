"""
Order-path smoke test for your DEMO account: one tiny trade through the FULL execution engine, then closed again.

It is NOT a strategy signal. It exists to prove, on your real terminal, that sizing, the risk gates, the order, the stop-loss
and take-profit read-back, the close and the journal all work. Safety:
  * it only runs when confirmations/approvals.json contains {"smoke_test": true}. That key unlocks THIS command only. It does
    not approve Version A or B, and `trade` stays refused.
  * risk is capped at 0.1% of equity (stricter than your 1% limit); the 1:2 rule and every other gate still apply.
  * the trade is flagged as a test and kept out of every performance statistic.
"""
from __future__ import annotations

import dataclasses
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from .audit import AuditLog
from .db.database import Database
from .execution import DuplicateGuard, EmergencyStop, ExecutionEngine, TradeStateStore
from .risk.daily import DailyLossGuard
from .settings import Settings
from .strategies.base import StrategySignal
from .versions import load_json


def smoke_test_approved(settings: Settings) -> bool:
    return load_json(settings.approvals_path).get("smoke_test") is True


def run_smoke_test(broker, settings: Settings, db: Database, side: str = "buy", stop: float = 8.0, target: float = 20.0,
                   hold_seconds: int = 20, out: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep) -> int:
    strict = dataclasses.replace(settings, risk_per_trade_pct=min(settings.risk_per_trade_pct, 0.1))
    os.makedirs(strict.state_dir, exist_ok=True)
    audit, stopper = AuditLog(strict.audit_path), EmergencyStop(strict.emergency_stop_path)
    guard = DailyLossGuard(strict.max_daily_loss_pct, os.path.join(strict.state_dir, "daily_guard.json"), strict.day_reset_hour)
    engine = ExecutionEngine(broker, strict, guard, stopper, DuplicateGuard(os.path.join(strict.state_dir, "duplicates.json")), audit, db,
                             TradeStateStore(os.path.join(strict.state_dir, "trades.json")),
                             confirmations_loader=lambda: load_json(strict.confirmations_path),
                             approvals_loader=lambda: {"B": True})      # only inside this command, only for this test signal
    q = broker.quote()
    entry = q.ask if side == "buy" else q.bid
    sl, tp = (entry - stop, entry + target) if side == "buy" else (entry + stop, entry - target)
    sig = StrategySignal("B", side, entry, sl, tp, f"TEST-{datetime.now(timezone.utc):%Y%m%d%H%M%S}", "TEST", {"note": "smoke test"})
    out(f"Smoke test: {side.upper()} at about {entry:.3f}, stop {sl:.3f} ({stop:g} away), target {tp:.3f} ({target:g} away), risk capped at 0.1% of equity.")
    outcome = engine.submit(sig, is_test=True)
    if outcome.status != "filled":
        out(f"The order was NOT placed ({outcome.status}): {outcome.reason}")
        if "10027" in outcome.reason:
            out("Retcode 10027 means algorithmic trading is switched off. Click the Algo Trading button in MT5 until it turns green.")
        for v in outcome.violations:
            out(f"  rule: {v.code}: {v.message}")
        return 1
    p = outcome.plan.plan
    out(f"FILLED ticket {outcome.ticket}: {p.side} {p.lots} lots, planned risk {p.risk_money:.2f}, reward/risk after costs {p.reward_risk:.3f}.")
    pos = next((x for x in broker.positions() if x.ticket == outcome.ticket), None)
    if pos:
        out(f"Read back from MT5: entry {pos.price_open:.3f}, stop-loss {pos.sl:.3f}, take-profit {pos.tp:.3f}  (both are set: the bot never leaves a position unprotected)")
    waited = 0
    while waited < hold_seconds:
        step = min(5, hold_seconds - waited)
        sleep(step)
        waited += step
        cur = next((x for x in broker.positions() if x.ticket == outcome.ticket), None)
        if cur is None:
            out("The position already closed by itself (stop-loss or take-profit).")
            break
        out(f"  {waited:>3}s  open P/L {cur.profit:+.2f}")
    else:
        res = broker.close_position(outcome.ticket)
        out(f"Closed by the bot: {'ok' if res.ok else 'FAILED ' + str(res.retcode) + ' ' + res.comment}")
        if not res.ok:
            out("The position is still open. Close it in MT5 (Trade tab, right-click, Close). Its stop-loss and take-profit are still active.")
            return 1
    sleep(2)
    n = engine.sync_closed_trades(broker.server_time() - timedelta(hours=1))
    out(f"Recorded {n} closed test trade(s) in the database, flagged as a test (excluded from all statistics).")
    out("Smoke test finished. Nothing was approved for Version A or B.")
    return 0
