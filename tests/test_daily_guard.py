import os
import tempfile
import unittest
from datetime import datetime

from sdqm.risk.daily import DailyLossGuard

D1 = datetime(2026, 11, 5, 9, 0)
D2 = datetime(2026, 11, 6, 9, 0)


class DailyGuardTests(unittest.TestCase):
    def test_locks_at_exactly_two_percent_not_before(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 10_000)
        g.update(D1, 9_801)
        self.assertFalse(g.locked)
        g.update(D1, 9_800)
        self.assertTrue(g.locked)
        self.assertEqual(len(g.events), 1)
        self.assertEqual(g.events[0]["type"], "daily_lock")

    def test_stays_locked_even_if_equity_recovers(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 10_000)
        g.update(D1, 9_790)
        g.update(D1, 10_100)
        self.assertTrue(g.locked)
        self.assertFalse(g.can_open(D1, 10_100, 50)[0])

    def test_unlocks_on_the_next_day_with_new_start_equity(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 10_000)
        g.update(D1, 9_790)
        g.update(D2, 9_790)
        self.assertFalse(g.locked)
        self.assertEqual(g.state["start_equity"], 9_790)

    def test_open_exposure_counts_because_equity_is_used(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 10_000)
        g.update(D1, 9_790)  # floating loss on an open trade
        self.assertTrue(g.locked)

    def test_planned_risk_must_fit_the_remaining_budget(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 10_000)
        ok, _ = g.can_open(D1, 9_900, 100.0)   # budget left is exactly 100
        self.assertTrue(ok)
        ok, why = g.can_open(D1, 9_900, 100.01)
        self.assertFalse(ok)
        self.assertIn("remaining", why)

    def test_works_with_any_balance(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 25_000)
        g.update(D1, 24_500)
        self.assertTrue(g.locked)

    def test_reset_hour_moves_the_day_boundary(self):
        g = DailyLossGuard(2.0, reset_hour=3)
        self.assertEqual(g.trading_day(datetime(2026, 11, 5, 1, 0)), "2026-11-04")
        self.assertEqual(g.trading_day(datetime(2026, 11, 5, 3, 0)), "2026-11-05")

    def test_lock_callback_fires_once(self):
        seen = []
        g = DailyLossGuard(2.0, on_lock=seen.append)
        g.update(D1, 10_000)
        g.update(D1, 9_700)
        g.update(D1, 9_600)
        self.assertEqual(len(seen), 1)

    def test_state_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "daily.json")
            g = DailyLossGuard(2.0, state_path=path)
            g.update(D1, 10_000)
            g.update(D1, 9_700)
            g2 = DailyLossGuard(2.0, state_path=path)
            g2.update(D1, 9_900)
            self.assertTrue(g2.locked)
            self.assertEqual(g2.state["start_equity"], 10_000)

    def test_can_set_the_true_start_equity_after_a_mid_day_restart(self):
        g = DailyLossGuard(2.0)
        g.update(D1, 9_850)          # restarted after an earlier loss: start equity is wrong
        g.set_start_equity(10_000)   # corrected from history
        g.update(D1, 9_850)
        self.assertAlmostEqual(g.loss_pct(9_850), 1.5)

    def test_status_for_the_dashboard(self):
        g = DailyLossGuard(2.0)
        s = g.update(D1, 10_000)
        self.assertEqual((s["limit_pct"], s["locked"], s["budget_left"]), (2.0, False, 200.0))


if __name__ == "__main__":
    unittest.main()
