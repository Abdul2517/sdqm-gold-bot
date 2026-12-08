import os
import tempfile
import unittest
from datetime import datetime

from sdqm.audit import AuditLog
from sdqm.db import Database
from sdqm.execution import (ConnectionMonitor, DuplicateGuard, EmergencyStop, ExecutionEngine, TradeStateStore)
from sdqm.mt5.fake import FakeBroker
from sdqm.risk.daily import DailyLossGuard
from sdqm.settings import Settings
from sdqm.strategies.base import StrategySignal

ALL_CONFIRMED = {f"U{n}": {"answer": "x", "confirmed_by": "t"} for n in range(1, 16)}


def sig(version="B", side="buy", sl=3996.0, tp=4012.0, sid="s1"):
    return StrategySignal(version, side, 4000.2, sl, tp, sid, "H1", {})


_RIGS = []


def tearDownModule():
    for rig in _RIGS:
        rig.db.close()
        rig.dir.cleanup()


class Rig:
    def __init__(self, approvals=None, confirmations=None, equity=10_000.0, **broker_kw):
        self.dir = tempfile.TemporaryDirectory()
        _RIGS.append(self)
        d = self.dir.name
        self.t = [1000.0]
        self.broker = FakeBroker(equity=equity, **broker_kw)
        self.db = Database(":memory:")
        self.stop = EmergencyStop(os.path.join(d, "STOP"))
        self.guard = DailyLossGuard(2.0)
        self.dup = DuplicateGuard(None, 30, clock=lambda: self.t[0])
        self.audit = AuditLog(os.path.join(d, "audit.jsonl"))
        self.state = TradeStateStore(os.path.join(d, "trades.json"))
        self.engine = ExecutionEngine(self.broker, Settings(), self.guard, self.stop, self.dup, self.audit, self.db, self.state,
                                      confirmations_loader=lambda: confirmations or {}, approvals_loader=lambda: approvals or {})

    def orders(self):
        return len(self.broker.orders)


class DefaultsAreSafe(unittest.TestCase):
    def test_nothing_is_sent_without_approval(self):
        r = Rig()
        out = r.engine.submit(sig())
        self.assertEqual((out.status, r.orders()), ("blocked", 0))
        self.assertEqual(r.db.query("SELECT code FROM rejections")[0]["code"], "not_approved")

    def test_version_a_cannot_trade_even_if_approved(self):
        r = Rig(approvals={"A": True})
        self.assertEqual(r.engine.submit(sig("A")).status, "blocked")
        self.assertEqual(r.orders(), 0)

    def test_version_a_with_everything_confirmed_and_approved_is_allowed_to_reach_the_gates(self):
        r = Rig(approvals={"A": True}, confirmations=ALL_CONFIRMED)
        self.assertEqual(r.engine.submit(sig("A")).status, "filled")

    def test_only_an_explicit_true_counts(self):
        r = Rig(approvals={"B": "yes"})
        self.assertEqual(r.engine.submit(sig()).status, "blocked")


class HappyPath(unittest.TestCase):
    def setUp(self):
        self.r = Rig(approvals={"B": True})

    def test_filled_order_has_sl_tp_and_is_recorded_everywhere(self):
        out = self.r.engine.submit(sig())
        self.assertEqual(out.status, "filled")
        o = self.r.broker.orders[0]
        self.assertEqual((o["sl"], o["tp"], o["volume"]), (3996.0, 4012.0, 0.23))
        self.assertEqual(self.r.db.count("orders", "status='filled'"), 1)
        self.assertEqual(self.r.state.get(out.ticket)["risk_money"], out.plan.plan.risk_money)
        events = [e["event"] for e in self.r.audit.read()]
        self.assertEqual(events, ["order_attempt", "order_executed"])

    def test_risk_is_one_percent_of_equity_at_entry(self):
        out = self.r.engine.submit(sig())
        self.assertLessEqual(out.plan.plan.risk_money, 100.0)
        self.assertGreater(out.plan.plan.risk_money, 90.0)

    def test_the_same_setup_is_never_sent_twice(self):
        self.r.engine.submit(sig())
        self.r.broker._positions.clear()
        self.r.t[0] += 100
        self.assertEqual(self.r.engine.submit(sig()).status, "blocked")
        self.assertEqual(self.r.orders(), 1)

    def test_orders_are_spaced(self):
        self.r.engine.submit(sig(sid="a"))
        self.r.broker._positions.clear()
        self.r.t[0] += 5
        self.assertEqual(self.r.engine.submit(sig(sid="b")).status, "blocked")
        self.r.t[0] += 60
        self.assertEqual(self.r.engine.submit(sig(sid="b")).status, "filled")


class Rejections(unittest.TestCase):
    def test_emergency_stop_blocks(self):
        r = Rig(approvals={"B": True})
        r.stop.trigger("test")
        self.assertEqual(r.engine.submit(sig()).status, "blocked")
        self.assertEqual(r.orders(), 0)

    def test_a_real_account_blocks_and_sets_the_emergency_stop(self):
        r = Rig(approvals={"B": True}, trade_mode=2)
        self.assertEqual(r.engine.submit(sig()).status, "blocked")
        self.assertTrue(r.stop.active())
        self.assertEqual(r.orders(), 0)

    def test_minimum_lot_above_the_risk_is_rejected_not_forced(self):
        r = Rig(approvals={"B": True}, equity=100.0)
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "rejected")
        self.assertIn("plan_min_lot_exceeds_risk", [v.code for v in out.violations])
        self.assertEqual(r.orders(), 0)

    def test_reward_below_one_to_two_is_rejected(self):
        r = Rig(approvals={"B": True})
        out = r.engine.submit(sig(tp=4006.0))
        self.assertEqual(out.status, "rejected")
        self.assertEqual(r.orders(), 0)

    def test_missing_levels_never_reach_the_broker(self):
        r = Rig(approvals={"B": True})
        self.assertEqual(r.engine.submit(sig(sl=None)).status, "rejected")
        self.assertEqual(r.orders(), 0)

    def test_second_position_is_refused(self):
        r = Rig(approvals={"B": True})
        r.broker.add_position()
        out = r.engine.submit(sig())
        self.assertIn("position_limit", [v.code for v in out.violations])
        self.assertEqual(r.orders(), 0)

    def test_daily_loss_lock_blocks_new_trades(self):
        r = Rig(approvals={"B": True})
        r.guard.update(r.broker.server_time(), 10_000)
        r.broker.set_equity(9_790)
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "rejected")
        self.assertIn("daily_limit", [v.code for v in out.violations])
        self.assertEqual(r.orders(), 0)

    def test_trade_that_would_break_the_daily_budget_is_refused(self):
        r = Rig(approvals={"B": True})
        r.guard.update(r.broker.server_time(), 10_000)
        r.broker.set_equity(9_850)       # 1.5% down, only 50 left but a trade risks about 98
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "rejected")
        self.assertEqual(r.orders(), 0)

    def test_no_connection_blocks(self):
        r = Rig(approvals={"B": True})
        r.broker.connected, r.broker.reconnect_ok = False, False
        r.engine.monitor = ConnectionMonitor(r.broker.is_connected, r.broker.reconnect, max_attempts=2, sleep=lambda s: None)
        self.assertEqual(r.engine.submit(sig()).status, "blocked")
        self.assertEqual(r.orders(), 0)
        self.assertEqual(r.broker.reconnect_calls, 2)

    def test_recovers_after_a_reconnect(self):
        r = Rig(approvals={"B": True})
        r.broker.connected = False
        r.engine.monitor = ConnectionMonitor(r.broker.is_connected, r.broker.reconnect, sleep=lambda s: None)
        self.assertEqual(r.engine.submit(sig()).status, "filled")


class BrokerFailures(unittest.TestCase):
    def test_a_rejected_order_is_recorded_and_can_be_retried_later(self):
        r = Rig(approvals={"B": True})
        r.broker.accept_orders = False
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "failed")
        self.assertEqual(r.db.count("errors"), 1)
        r.broker.accept_orders = True
        r.t[0] += 60
        self.assertEqual(r.engine.submit(sig()).status, "filled")

    def test_missing_levels_after_the_fill_are_repaired(self):
        r = Rig(approvals={"B": True})
        r.broker.drop_levels = True
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "filled")
        self.assertEqual(len(r.broker.modify_calls), 1)
        self.assertEqual(r.broker.positions()[0].sl, 3996.0)

    def test_if_levels_cannot_be_repaired_the_position_is_closed_and_trading_stops(self):
        r = Rig(approvals={"B": True})
        r.broker.drop_levels, r.broker.modify_ok = True, False
        out = r.engine.submit(sig())
        self.assertEqual(out.status, "protected_close")
        self.assertEqual(r.broker.positions(), [])
        self.assertTrue(r.stop.active())
        r.t[0] += 100
        self.assertEqual(r.engine.submit(sig(sid="next")).status, "blocked")


class AfterTheOrder(unittest.TestCase):
    def test_breakeven_is_a_tightening_only_for_version_b(self):
        r = Rig(approvals={"B": True})
        out = r.engine.submit(sig())
        entry = r.state.get(out.ticket)["entry"]
        r.broker.set_quote(entry + 9.0, entry + 9.2)      # up by more than the initial risk
        self.assertEqual(len(r.engine.manage_positions()), 1)
        self.assertEqual(r.broker.positions()[0].sl, entry)
        self.assertEqual(r.engine.manage_positions(), [])  # only once

    def test_breakeven_never_widens_a_stop(self):
        r = Rig(approvals={"B": True})
        out = r.engine.submit(sig())
        r.broker.modify_levels(out.ticket, 4001.0, 4012.0)          # stop already above the entry
        r.broker.set_quote(4015.0, 4015.2)
        r.engine.manage_positions()
        self.assertEqual(r.broker.positions()[0].sl, 4001.0)

    def test_closed_trades_go_to_the_database_and_test_trades_stay_out_of_the_statistics(self):
        r = Rig(approvals={"B": True})
        real = r.engine.submit(sig(sid="real"))
        r.broker._positions.clear()
        r.t[0] += 60
        test = r.engine.submit(sig(sid="test"), is_test=True)
        r.broker.deals = [{"ticket": 1, "position_id": real.ticket, "time": datetime(2026, 11, 5, 12), "profit": -97.0, "price": 3996.0},
                          {"ticket": 2, "position_id": test.ticket, "time": datetime(2026, 11, 5, 12), "profit": -10.0, "price": 3996.0}]
        self.assertEqual(r.engine.sync_closed_trades(datetime(2026, 11, 5)), 2)
        self.assertEqual(r.engine.sync_closed_trades(datetime(2026, 11, 5)), 0)          # not recorded twice
        self.assertEqual(r.db.count("trades"), 2)
        self.assertEqual(r.db.count("trades", "is_test=0"), 1)
        self.assertAlmostEqual(r.db.query("SELECT r_multiple FROM trades WHERE is_test=0")[0]["r_multiple"], -97.0 / real.plan.plan.risk_money)

    def test_trade_state_survives_a_restart(self):
        r = Rig(approvals={"B": True})
        out = r.engine.submit(sig())
        again = TradeStateStore(r.state.path)
        self.assertEqual(again.get(out.ticket)["setup_id"], "s1")


if __name__ == "__main__":
    unittest.main()
