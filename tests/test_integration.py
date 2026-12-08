"""The real Version B strategy (original strategy.py), the risk engine, the backtester and the database working together."""
import unittest

import pandas as pd

from tests import scenario as selftest
from sdqm.backtest import BacktestConfig, Backtester
from sdqm.backtest.engine import save_result
from sdqm.db import Database
from sdqm.strategies import VersionAStrategy, VersionBStrategy
from tests.common import GOLD
from tests.test_strategies import TEST_PARAMS


def scenario_with_follow_through(drop_to=1955.0, bars=6):
    rows = selftest.build_sell_scenario()
    start = rows[-1][3]
    for k in range(1, bars + 1):
        c = start + (drop_to - start) * k / bars
        p = rows[-1][3]
        rows.append((p, max(p, c) + 0.3, min(p, c) - 0.3, c))
    df = selftest.to_df(rows)
    df["spread"] = 20
    return df


class RealStrategyThroughTheBacktester(unittest.TestCase):
    def run_it(self, fallback_rr, drop_to=1955.0, strategy=None):
        df = scenario_with_follow_through(drop_to)
        b = strategy or VersionBStrategy(overrides={**TEST_PARAMS, "fallback_rr": fallback_rr})
        cfg = BacktestConfig.for_version("B", entry_tf="H1", warmup_bars=60, lookback_bars=500, session=None, breakeven_at_r=None)
        return Backtester(b, {"H1": df}, GOLD, cfg).run("integration")

    def test_a_detected_setup_becomes_a_filled_and_closed_trade(self):
        r = self.run_it(fallback_rr=2.6)
        self.assertEqual(r.status, "completed")
        self.assertEqual(len(r.trades), 1)
        t = r.trades.iloc[0]
        self.assertEqual((t.side, t.exit_reason), ("sell", "tp"))
        self.assertGreater(t.r, 2.0)
        self.assertGreater(r.equity["equity"].iloc[-1], 10_000)
        self.assertLessEqual(t.lots * 100 * abs(t.entry - t.sl) , 10_000 * 0.0105 + 1)   # about 1% of equity at risk

    def test_the_old_two_r_fallback_target_is_rejected_by_the_cost_aware_one_to_two_rule(self):
        r = self.run_it(fallback_rr=2.0)
        self.assertEqual(len(r.trades), 0)
        self.assertEqual(r.rejections.get("plan_reward_risk_below_min"), 1)

    def test_a_setup_whose_stop_is_hit_loses_about_one_percent(self):
        # price rallies instead of falling, so the stop is hit
        rows = selftest.build_sell_scenario()
        for k in range(1, 7):
            p = rows[-1][3]
            c = p + 4
            rows.append((p, c + 0.3, p - 0.3, c))
        df = selftest.to_df(rows)
        df["spread"] = 20
        cfg = BacktestConfig.for_version("B", entry_tf="H1", warmup_bars=60, lookback_bars=500, session=None, breakeven_at_r=None)
        res = Backtester(VersionBStrategy(overrides={**TEST_PARAMS, "fallback_rr": 2.6}), {"H1": df}, GOLD, cfg).run()
        t = res.trades.iloc[0]
        self.assertEqual(t.exit_reason, "sl")
        self.assertTrue(-1.3 < t.r < -0.9, t.r)
        self.assertGreater(10_000 - res.equity["equity"].iloc[-1], 80)
        self.assertLess((10_000 - res.equity["equity"].iloc[-1]) / 10_000 * 100, 2.0)

    def test_results_are_stored_and_reproducible(self):
        a, b = self.run_it(2.6), self.run_it(2.6)
        self.assertEqual(a.run_id, b.run_id)
        pd.testing.assert_frame_equal(a.trades, b.trades)
        db = Database(":memory:")
        save_result(db, a)
        self.assertEqual(db.backtest_run(a.run_id)["summary"]["trades"], 1)

    def test_version_a_cannot_be_backtested_into_existence(self):
        df = scenario_with_follow_through()
        cfg = BacktestConfig.for_version("A", entry_tf="H1", warmup_bars=60, session=None)
        r = Backtester(VersionAStrategy(), {"H1": df, "H4": df}, GOLD, cfg).run()
        self.assertEqual((r.status, len(r.trades)), ("blocked", 0))


if __name__ == "__main__":
    unittest.main()
