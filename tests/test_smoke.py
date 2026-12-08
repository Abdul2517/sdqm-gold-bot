import json
import os
import tempfile
import unittest
from datetime import datetime

from sdqm.db import Database
from sdqm.mt5.fake import FakeBroker
from sdqm.settings import Settings
from sdqm.smoke import run_smoke_test, smoke_test_approved
from tests.test_cli import Env, db_at

_DIRS = []


def tearDownModule():
    for d in _DIRS:
        d.cleanup()


def rig(**broker_kw):
    d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    _DIRS.append(d)
    settings = Settings(state_dir=os.path.join(d.name, "state"), log_dir=os.path.join(d.name, "logs"),
                        confirmations_dir=os.path.join(d.name, "conf"), emergency_stop_path=os.path.join(d.name, "STOP"))
    os.makedirs(settings.confirmations_dir)
    broker = FakeBroker(**broker_kw)
    db = Database(":memory:")
    lines = []
    return settings, broker, db, lines


def go(settings, broker, db, lines, **kw):
    return run_smoke_test(broker, settings, db, hold_seconds=kw.pop("hold", 10), out=lines.append, sleep=lambda s: None, **kw)


class SmokeTestUnit(unittest.TestCase):
    def test_a_tiny_protected_trade_is_placed_and_closed_and_flagged_as_a_test(self):
        settings, broker, db, lines = rig()
        broker.deals = [{"ticket": 1, "position_id": 1001, "time": datetime(2026, 11, 5, 12), "profit": -0.4, "price": 4000.0}]
        self.assertEqual(go(settings, broker, db, lines), 0)
        self.assertEqual(len(broker.orders), 1)
        o = broker.orders[0]
        self.assertTrue(o["sl"] > 0 and o["tp"] > 0)
        self.assertEqual(o["volume"], 0.01)
        self.assertEqual(broker.positions(), [])                      # closed again
        self.assertEqual(broker.close_calls, [1001])
        self.assertEqual(db.count("orders", "is_test=1 AND status='filled'"), 1)
        self.assertEqual((db.count("trades", "is_test=1"), db.count("trades", "is_test=0")), (1, 0))
        text = "\n".join(lines)
        self.assertIn("FILLED ticket 1001", text)
        self.assertIn("stop-loss", text)
        self.assertIn("flagged as a test", text)

    def test_risk_is_capped_at_a_tenth_of_a_percent_even_though_the_limit_is_one_percent(self):
        settings, broker, db, lines = rig()
        self.assertEqual(settings.risk_per_trade_pct, 1.0)
        go(settings, broker, db, lines)
        self.assertEqual(broker.orders[0]["volume"], 0.01)          # 1% would have allowed about 0.12 lots
        risk = float([l for l in lines if "planned risk" in l][0].split("planned risk ")[1].split(",")[0])
        self.assertLessEqual(risk, 10.0)

    def test_sell_side_has_its_levels_the_right_way_round(self):
        settings, broker, db, lines = rig()
        self.assertEqual(go(settings, broker, db, lines, side="sell"), 0)
        o = broker.orders[0]
        self.assertTrue(o["tp"] < 4000.0 < o["sl"])

    def test_the_one_to_two_rule_still_applies(self):
        settings, broker, db, lines = rig()
        self.assertEqual(go(settings, broker, db, lines, stop=8.0, target=10.0), 1)       # 10 / 8.05 is under 2
        self.assertEqual(len(broker.orders), 0)
        self.assertIn("reward_risk_below_min", "\n".join(lines))

    def test_a_too_small_account_is_refused_not_forced(self):
        settings, broker, db, lines = rig(equity=100.0)
        self.assertEqual(go(settings, broker, db, lines), 1)
        self.assertEqual(len(broker.orders), 0)
        self.assertIn("min_lot_exceeds_risk", "\n".join(lines))

    def test_the_emergency_stop_blocks_it(self):
        settings, broker, db, lines = rig()
        open(settings.emergency_stop_path, "w").close()
        self.assertEqual(go(settings, broker, db, lines), 1)
        self.assertEqual(len(broker.orders), 0)

    def test_algo_trading_off_gets_a_clear_hint(self):
        settings, broker, db, lines = rig()
        broker.accept_orders, broker.retcode_on_reject = False, 10027
        self.assertEqual(go(settings, broker, db, lines), 1)
        self.assertIn("Algo Trading", "\n".join(lines))

    def test_a_position_that_cannot_be_closed_is_reported_loudly(self):
        settings, broker, db, lines = rig()
        broker.close_position = lambda t: __import__("sdqm.mt5.api", fromlist=["OrderResult"]).OrderResult(False, 10018, None, "market closed")
        self.assertEqual(go(settings, broker, db, lines), 1)
        self.assertIn("still open", "\n".join(lines))
        self.assertIn("stop-loss and take-profit are still active", "\n".join(lines))


class SmokeTestCommand(unittest.TestCase):
    def approve(self, e, value):
        os.makedirs(e.environ["CONFIRMATIONS_DIR"], exist_ok=True)
        with open(os.path.join(e.environ["CONFIRMATIONS_DIR"], "approvals.json"), "w") as f:
            json.dump({"smoke_test": value} if value != "none" else {}, f)

    def test_it_refuses_without_the_explicit_flag_and_never_contacts_mt5(self):
        e = Env()
        code, text = e.run("smoke-test")
        self.assertEqual((code, e.calls, len(e.broker.orders)), (2, 0, 0))
        self.assertIn("NOT approved", text)

    def test_only_an_explicit_true_counts(self):
        e = Env()
        self.approve(e, "yes")
        self.assertEqual(e.run("smoke-test")[0], 2)
        self.assertEqual(e.calls, 0)

    def test_with_the_flag_it_places_one_order_and_trading_stays_refused(self):
        e = Env()
        self.approve(e, True)
        e.broker.deals = [{"ticket": 1, "position_id": 1001, "time": datetime(2026, 3, 20, 12), "profit": -0.4, "price": 4000.0}]
        code, text = e.run("smoke-test", "--hold", "0")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(e.broker.orders), 1)
        db = db_at(e.environ["DB_PATH"])
        self.assertEqual(db.count("orders", "is_test=1"), 1)
        calls_before = e.calls
        code, text = e.run("trade", "--once")                      # the smoke-test flag must NOT unlock trading
        self.assertEqual(code, 2)
        self.assertEqual((e.calls, len(e.broker.orders)), (calls_before, 1))

    def test_a_real_account_is_refused(self):
        e = Env()
        self.approve(e, True)
        e.broker.trade_mode = 2
        code, text = e.run("smoke-test", "--hold", "0")
        self.assertEqual(code, 3)
        self.assertEqual(len(e.broker.orders), 0)

    def test_the_approval_helper(self):
        settings, *_ = rig()
        self.assertFalse(smoke_test_approved(settings))
        with open(settings.approvals_path, "w") as f:
            json.dump({"smoke_test": True}, f)
        self.assertTrue(smoke_test_approved(settings))


if __name__ == "__main__":
    unittest.main()
