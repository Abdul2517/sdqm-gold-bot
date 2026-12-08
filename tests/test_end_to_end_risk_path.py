"""A whole trade decision using only the new safety core and fakes: plan, rules, validation, post-fill check."""
import os
import tempfile
import unittest
from datetime import datetime

from sdqm.audit import AuditLog
from sdqm.execution.safety import DuplicateGuard, EmergencyStop, OrderRequest, validate_order, verify_position_levels
from sdqm.risk.daily import DailyLossGuard
from sdqm.risk.rules import pre_trade_violations
from sdqm.risk.sizing import plan_trade
from sdqm.versions import executable_versions
from tests.common import COSTS, GOLD, QUOTE


class EndToEnd(unittest.TestCase):
    def decide(self, d, approvals, emergency=False):
        now, equity = datetime(2026, 11, 5, 10, 0), 10_000.0
        guard = DailyLossGuard(2.0, os.path.join(d, "daily.json"))
        stop = EmergencyStop(os.path.join(d, "STOP"))
        if emergency:
            stop.trigger("test")
        guard.update(now, equity)
        plan = plan_trade("buy", QUOTE, 3996.0, 4012.0, equity, GOLD, 1.0, 2.0, COSTS)
        allowed = executable_versions({}, approvals)
        viol = pre_trade_violations(plan_result=plan, open_positions=0,
                                    guard_allows=guard.can_open(now, equity, plan.plan.risk_money),
                                    emergency_active=stop.active(), demo_ok=True, version_allowed="B" in allowed,
                                    equity=equity, risk_pct=1.0)
        return plan, viol, allowed

    def test_nothing_trades_without_explicit_approval(self):
        with tempfile.TemporaryDirectory() as d:
            _, viol, allowed = self.decide(d, approvals={})
            self.assertEqual(allowed, ())
            self.assertEqual({v.code for v in viol}, {"version_not_allowed"})

    def test_approved_version_passes_every_check_and_the_fill_is_verified(self):
        with tempfile.TemporaryDirectory() as d:
            plan, viol, allowed = self.decide(d, approvals={"B": True})
            self.assertEqual(viol, [])
            p = plan.plan
            req = OrderRequest("XAUUSD", "buy", p.lots, p.entry, p.sl, p.tp, "setup-1", "B", 1)
            self.assertEqual(validate_order(req, GOLD, QUOTE, "XAUUSD", allowed), [])
            self.assertTrue(DuplicateGuard(os.path.join(d, "dup.json")).claim("setup-1"))
            self.assertEqual(verify_position_levels(p.sl, p.tp, {"sl": p.sl, "tp": p.tp}), [])
            audit = AuditLog(os.path.join(d, "audit.jsonl"))
            audit.log("order_executed", version="B", lots=p.lots)
            self.assertEqual(audit.read()[0]["event"], "order_executed")

    def test_emergency_stop_blocks_even_an_approved_version(self):
        with tempfile.TemporaryDirectory() as d:
            _, viol, _ = self.decide(d, approvals={"B": True}, emergency=True)
            self.assertEqual({v.code for v in viol}, {"emergency_stop"})


if __name__ == "__main__":
    unittest.main()
