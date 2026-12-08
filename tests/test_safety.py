import os
import tempfile
import unittest

from sdqm.execution.safety import (ConnectionMonitor, DemoGuard, DuplicateGuard, EmergencyStop, LiveAccountError,
                                   OrderRequest, validate_order, verify_position_levels)
from tests.common import GOLD, QUOTE


def order(**over):
    base = dict(symbol="XAUUSD", side="buy", volume=0.23, price=4000.2, sl=3996.0, tp=4012.0, setup_id="s1",
                version="B", magic=1)
    base.update(over)
    return OrderRequest(**base)


def problems(**over):
    return validate_order(order(**over), GOLD, QUOTE, "XAUUSD", allowed_versions=("B",))


class DemoGuardTests(unittest.TestCase):
    def test_only_a_demo_account_passes(self):
        DemoGuard.assert_demo(0)
        for mode in (1, 2, None):
            with self.assertRaises(LiveAccountError):
                DemoGuard.assert_demo(mode)


class EmergencyStopTests(unittest.TestCase):
    def test_trigger_blocks_and_survives_a_new_object(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "EMERGENCY_STOP")
            s = EmergencyStop(p)
            self.assertFalse(s.active())
            s.trigger("test")
            self.assertTrue(s.active())
            self.assertTrue(os.path.exists(p))
            self.assertTrue(EmergencyStop(p).active())      # another process sees the file
            s.clear()
            self.assertFalse(s.active())
            self.assertFalse(EmergencyStop(p).active())

    def test_creating_the_file_by_hand_also_stops_trading(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "EMERGENCY_STOP")
            open(p, "w").close()
            self.assertTrue(EmergencyStop(p).active())


class DuplicateGuardTests(unittest.TestCase):
    def test_same_setup_cannot_be_claimed_twice_and_orders_are_spaced(self):
        t = [1000.0]
        g = DuplicateGuard(None, min_seconds_between_orders=30, clock=lambda: t[0])
        self.assertTrue(g.claim("A"))
        self.assertFalse(g.claim("A"))
        self.assertFalse(g.claim("B"))      # too soon after the last order
        t[0] += 31
        self.assertTrue(g.claim("B"))
        t[0] += 31
        self.assertFalse(g.claim("A"))

    def test_claims_survive_a_restart_and_release_allows_a_retry(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "dup.json")
            t = [1000.0]
            g = DuplicateGuard(p, 30, clock=lambda: t[0])
            self.assertTrue(g.claim("A"))
            g2 = DuplicateGuard(p, 30, clock=lambda: t[0] + 100)
            self.assertFalse(g2.claim("A"))
            g2.release("A")
            self.assertTrue(g2.claim("A"))


class OrderValidationTests(unittest.TestCase):
    def test_good_order_passes(self):
        self.assertEqual(problems(), [])

    def test_each_problem_is_caught(self):
        self.assertTrue(any("symbol" in p for p in problems(symbol="EURUSD")))
        self.assertTrue(any("not allowed" in p for p in problems(version="A")))
        self.assertTrue(any("outside" in p for p in problems(volume=0.005)))
        self.assertTrue(any("multiple" in p for p in problems(volume=0.235)))
        self.assertTrue(any("required" in p for p in problems(sl=None)))
        self.assertTrue(any("required" in p for p in problems(tp=0)))
        self.assertTrue(any("wrong side" in p for p in problems(sl=4010.0)))
        self.assertTrue(any("away from the market" in p for p in problems(price=4010.0)))
        self.assertTrue(any("minimum distance" in p for p in problems(sl=4000.19)))
        self.assertTrue(any("side" in p for p in problems(side="hold")))

    def test_nothing_may_trade_when_no_version_is_approved(self):
        p = validate_order(order(), GOLD, QUOTE, "XAUUSD", allowed_versions=())
        self.assertTrue(any("not allowed" in x for x in p))

    def test_sell_order_levels(self):
        self.assertEqual(problems(side="sell", price=4000.0, sl=4004.0, tp=3988.0), [])
        self.assertTrue(problems(side="sell", price=4000.0, sl=3990.0, tp=3988.0))


class PostFillTests(unittest.TestCase):
    def test_matching_levels_pass(self):
        self.assertEqual(verify_position_levels(3996.0, 4012.0, {"sl": 3996.0, "tp": 4012.0}), [])

    def test_missing_or_changed_levels_are_reported(self):
        self.assertTrue(verify_position_levels(3996.0, 4012.0, None))
        self.assertTrue(verify_position_levels(3996.0, 4012.0, {"sl": 0.0, "tp": 4012.0}))
        self.assertTrue(verify_position_levels(3996.0, 4012.0, {"sl": 3996.0, "tp": 4013.0}))


class ConnectionMonitorTests(unittest.TestCase):
    def test_connected_needs_no_waiting(self):
        sleeps = []
        m = ConnectionMonitor(lambda: True, lambda: True, sleep=sleeps.append)
        self.assertTrue(m.ensure())
        self.assertEqual(sleeps, [])

    def test_reconnects_with_growing_waits(self):
        state = {"up": False, "tries": 0}
        events, sleeps = [], []

        def reconnect():
            state["tries"] += 1
            state["up"] = state["tries"] >= 3
            return state["up"]

        m = ConnectionMonitor(lambda: state["up"], reconnect, max_attempts=5, sleep=sleeps.append,
                              on_event=lambda n, f: events.append(n))
        self.assertTrue(m.ensure())
        self.assertEqual(sleeps, [2.0, 4.0, 8.0])
        self.assertEqual(events[0], "connection_lost")
        self.assertEqual(events[-1], "connection_restored")

    def test_gives_up_so_orders_stay_blocked(self):
        events = []
        m = ConnectionMonitor(lambda: False, lambda: False, max_attempts=3, sleep=lambda s: None,
                              on_event=lambda n, f: events.append(n))
        self.assertFalse(m.ensure())
        self.assertEqual(events[-1], "connection_gave_up")

    def test_a_crashing_reconnect_does_not_crash_the_bot(self):
        def boom():
            raise RuntimeError("terminal not found")

        m = ConnectionMonitor(lambda: False, boom, max_attempts=2, sleep=lambda s: None)
        self.assertFalse(m.ensure())


if __name__ == "__main__":
    unittest.main()
