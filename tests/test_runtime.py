import json
import os
import tempfile
import unittest

from tests import scenario as selftest

from sdqm.audit import AuditLog
from sdqm.data import CandleStore
from sdqm.db import Database
from sdqm.execution import ConnectionMonitor, DuplicateGuard, EmergencyStop, ExecutionEngine, TradeStateStore
from sdqm.mt5.fake import FakeBroker
from sdqm.risk.daily import DailyLossGuard
from sdqm.runtime import MonitorService, read_status, run_forever
from sdqm.settings import Settings
from sdqm.strategies import VersionAStrategy, VersionBStrategy
from tests.test_strategies import TEST_PARAMS

SCENARIO = selftest.to_df(selftest.build_sell_scenario())
_DIRS = []


def tearDownModule():
    for d in _DIRS:
        d.cleanup()


class Rig:
    def __init__(self, approvals=None, trade=False, **broker_kw):
        d = tempfile.TemporaryDirectory()
        _DIRS.append(d)
        self.d = d.name
        self.settings = Settings(state_dir=os.path.join(self.d, "state"), log_dir=os.path.join(self.d, "logs"),
                                 confirmations_dir=os.path.join(self.d, "conf"))
        os.makedirs(self.settings.confirmations_dir)
        with open(self.settings.approvals_path, "w") as f:
            json.dump(approvals or {}, f)
        self.broker = FakeBroker(**broker_kw)
        self.broker.frames["H1"] = SCENARIO
        self.broker.set_quote(2002.4, 2002.6)               # the synthetic chart trades around 2000
        self.db = Database(":memory:")
        self.stop = EmergencyStop(os.path.join(self.d, "STOP"))
        self.guard = DailyLossGuard(2.0)
        self.audit = AuditLog(self.settings.audit_path)
        self.dup = DuplicateGuard(None, 0)
        self.store = CandleStore(self.db)
        engine = None
        if trade:
            engine = ExecutionEngine(self.broker, self.settings, self.guard, self.stop, self.dup, self.audit, self.db,
                                     TradeStateStore(None))
        self.svc = MonitorService(self.broker, self.settings, self.db, [VersionAStrategy(), VersionBStrategy(overrides={**TEST_PARAMS, "fallback_rr": 2.6})],
                                  self.guard, self.stop, self.audit, store=self.store, engine=engine, entry_tf="H1", dup=self.dup)

    def snapshot(self):
        return read_status(self.settings.status_path)


class ObserveOnly(unittest.TestCase):
    def test_it_finds_and_records_version_b_setups_but_never_sends_an_order(self):
        r = Rig(approvals={"B": True})                      # even an approval cannot make observe-only mode trade
        out = r.svc.cycle()
        self.assertEqual(out, {"status": "ok", "evaluated": True})
        self.assertEqual(len(r.broker.orders), 0)
        self.assertEqual(r.db.count("setups", "version='B'"), 1)
        sig = r.db.query("SELECT * FROM signals")[0]
        self.assertEqual((sig["version"], sig["status"]), ("B", "detected_not_executed"))
        self.assertEqual(r.db.count("orders"), 0)

    def test_version_a_stays_blocked_and_leaves_no_setups(self):
        r = Rig()
        r.svc.cycle()
        self.assertEqual(r.db.count("setups", "version='A'"), 0)
        snap = r.snapshot()
        self.assertEqual(snap["last_evaluation"]["A"]["status"], "blocked")
        self.assertIn("domain_break", snap["last_evaluation"]["A"]["unresolved"])

    def test_the_same_bar_is_not_evaluated_twice_and_nothing_is_duplicated(self):
        r = Rig()
        r.svc.cycle()
        self.assertFalse(r.svc.cycle()["evaluated"])
        self.assertTrue(r.svc.cycle(force=True)["evaluated"])
        self.assertEqual(r.db.count("signals"), 1)
        self.assertEqual(r.db.count("setups"), 1)

    def test_candles_are_stored_for_later_backtests(self):
        r = Rig()
        r.svc.cycle()
        self.assertEqual(r.db.count("candles", "tf='H1'"), len(SCENARIO))

    def test_the_status_snapshot_has_everything_the_dashboard_needs(self):
        r = Rig()
        r.svc.cycle()
        s = r.snapshot()
        for key in ("mode", "connected", "account", "quote", "daily", "positions", "emergency", "execution", "versions", "last_evaluation"):
            self.assertIn(key, s)
        self.assertIn("observe-only", s["mode"])
        self.assertIn("NOT approved", s["execution"]["message"])
        self.assertEqual(s["account"]["equity"], 10_000.0)
        self.assertEqual(s["versions"]["B"]["experimental"], True)
        self.assertEqual(s["versions"]["A"]["runnable"], False)

    def test_the_risk_rules_are_applied_informationally(self):
        r = Rig(equity=100.0)       # far too small for the minimum lot
        r.svc.cycle()
        self.assertIn("plan_min_lot_exceeds_risk", [x["code"] for x in r.db.query("SELECT code FROM rejections")])
        self.assertEqual(len(r.broker.orders), 0)

    def test_daily_lock_is_recorded_as_a_risk_event(self):
        r = Rig()
        r.svc.cycle()
        r.broker.set_equity(9_790)
        r.svc.cycle()
        self.assertEqual(r.db.count("risk_events", "type='daily_lock'"), 1)
        self.assertTrue(r.snapshot()["daily"]["locked"])
        self.assertEqual(r.db.query("SELECT locked FROM daily_risk")[0]["locked"], 1)

    def test_a_lost_connection_is_reported_and_does_not_crash(self):
        r = Rig()
        r.broker.connected, r.broker.reconnect_ok = False, False
        r.svc.connection = ConnectionMonitor(r.broker.is_connected, r.broker.reconnect, max_attempts=2, sleep=lambda s: None)
        self.assertEqual(r.svc.cycle()["status"], "disconnected")
        self.assertFalse(r.snapshot()["connected"])
        self.assertEqual(r.db.count("errors", "component='mt5'"), 1)

    def test_the_emergency_stop_is_visible(self):
        r = Rig()
        r.stop.trigger("test")
        r.svc.cycle()
        self.assertTrue(r.snapshot()["emergency"]["active"])


class TradingMode(unittest.TestCase):
    def test_without_approval_the_engine_blocks_everything(self):
        r = Rig(trade=True)
        r.svc.cycle()
        self.assertEqual(len(r.broker.orders), 0)
        self.assertEqual(r.db.query("SELECT code FROM rejections WHERE code='not_approved'")[0]["code"], "not_approved")
        self.assertEqual(r.db.query("SELECT status FROM signals")[0]["status"], "blocked")

    def test_with_approval_a_signal_becomes_one_protected_order_and_never_a_second(self):
        r = Rig(approvals={"B": True}, trade=True)
        r.svc.cycle()
        self.assertEqual(len(r.broker.orders), 1)
        o = r.broker.orders[0]
        self.assertTrue(o["sl"] > 0 and o["tp"] > 0)
        r.svc.cycle(force=True)
        self.assertEqual(len(r.broker.orders), 1)
        self.assertEqual(r.db.query("SELECT status FROM signals")[0]["status"], "filled")
        self.assertEqual(r.db.count("orders", "status='filled'"), 1)

    def test_version_a_never_trades_even_when_approved(self):
        r = Rig(approvals={"A": True}, trade=True)
        r.svc.cycle()
        self.assertEqual(r.db.count("signals", "version='A'"), 0)
        self.assertEqual(sum(1 for o in r.broker.orders), 0)


class StatusFile(unittest.TestCase):
    def test_a_briefly_locked_status_file_is_retried_not_fatal(self):
        import os
        from unittest import mock
        from sdqm.runtime.status import write_status
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _DIRS.append(d)
        path = os.path.join(d.name, "s.json")
        real, calls = os.replace, {"n": 0}

        def flaky(a, b):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("locked")
            return real(a, b)

        with mock.patch("sdqm.runtime.status.os.replace", flaky):
            write_status(path, {"ok": 1})
        self.assertEqual((calls["n"], read_status(path)), (3, {"ok": 1}))


class Loop(unittest.TestCase):
    def test_an_error_in_one_cycle_does_not_stop_the_loop(self):
        r = Rig()
        calls = {"n": 0}

        def flaky(force=False):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            return {"status": "ok"}

        r.svc.cycle = flaky
        sleeps = []
        run_forever(r.svc, interval=1, should_stop=lambda: calls["n"] >= 3, sleep=sleeps.append)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(r.db.count("errors", "component='runtime'"), 1)


if __name__ == "__main__":
    unittest.main()
