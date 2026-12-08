import random
import unittest

import pandas as pd

from sdqm.backtest import BacktestConfig, Backtester
from sdqm.backtest.explain import Recorder, breakdown, explain_rejections, format_discards, format_explanation
from sdqm.risk.sizing import CostModel, Quote, plan_trade
from sdqm.strategies import VersionBStrategy
from tests import scenario
from tests.common import GOLD
from tests.test_integration import scenario_with_follow_through
from tests.test_strategies import TEST_PARAMS

CFG = BacktestConfig.for_version("B", entry_tf="H1", warmup_bars=60, lookback_bars=500, session=None, breakeven_at_r=None)


def strategy(fallback_rr):
    return VersionBStrategy(overrides={**TEST_PARAMS, "fallback_rr": fallback_rr})


def scenario_with_a_demand_zone_below():
    """The usual sell setup, preceded by four solid green candles (a demand zone) well below the entry."""
    zone = [(1960 + 4 * k, 1964.15 + 4 * k, 1959.85 + 4 * k, 1964.0 + 4 * k) for k in range(4)]     # top 1976.15
    df = scenario.to_df(zone + scenario.build_sell_scenario() + [(2002.4, 2003.0, 1955.0, 1956.0)] * 6)
    df["spread"] = 20
    return df


class BreakdownAgreesWithTheRiskEngine(unittest.TestCase):
    def test_the_unrounded_numbers_match_plan_trade_on_random_trades(self):
        rng, checked = random.Random(11), 0
        for _ in range(500):
            side = rng.choice(("buy", "sell"))
            bid = 4000.0
            ask = bid + rng.uniform(0.05, 0.6)
            entry_hint = bid
            risk = rng.uniform(2, 40)
            reward_mult = rng.uniform(1.0, 3.0)
            sl = bid - risk if side == "buy" else bid + risk
            tp = bid + reward_mult * risk if side == "buy" else bid - reward_mult * risk
            slip, comm = rng.choice((0.0, 0.05, 0.1)), rng.choice((0.0, 7.0))
            b = breakdown(side, bid, ask, sl, tp, entry_hint, GOLD, slip, comm, 2.0)
            res = plan_trade(side, Quote(bid, ask), sl, tp, 1_000_000, GOLD, 1.0, 2.0, CostModel(slip, comm))
            if res.ok:
                self.assertAlmostEqual(res.plan.reward_risk, b["final_rr"], places=9)
                self.assertGreaterEqual(b["final_rr"], 2.0 - 1e-9)
            elif res.code == "reward_risk_below_min":
                self.assertIn(f"{b['final_rr']:.2f}", res.reason)
                self.assertLess(b["final_rr"], 2.0)
            checked += 1
            # the three deductions add up exactly to the gap between the strategy's ratio and the final one
            self.assertAlmostEqual(b["raw_rr"] - b["final_rr"], b["rr_lost_to_spread"] + b["rr_lost_to_slippage"] + b["rr_lost_to_commission"], places=9)
        self.assertEqual(checked, 500)

    def test_the_extra_target_distance_needed_really_reaches_the_minimum(self):
        b = breakdown("sell", 4000.0, 4000.2, 4010.0, 3980.0, 4000.0, GOLD, 0.05, 0.0, 2.0)
        longer = 3980.0 - b["extra_tp_dist_needed"]
        again = breakdown("sell", 4000.0, 4000.2, 4010.0, longer, 4000.0, GOLD, 0.05, 0.0, 2.0)
        self.assertAlmostEqual(again["final_rr"], 2.0, places=9)


class ExplainTheScenario(unittest.TestCase):
    def test_a_two_r_fallback_target_can_never_reach_one_to_two_after_costs(self):
        res, table = explain_rejections(strategy(2.0), {"H1": scenario_with_follow_through()}, GOLD, CFG)
        self.assertEqual((len(table), len(res.trades)), (1, 0))
        r = table.iloc[0]
        self.assertEqual((r["tp_source"], r["refused_for"]), ("fallback_rr", "reward_risk_below_min"))
        self.assertAlmostEqual(r["raw_rr"], 2.0, places=9)             # exactly 2R as built by the strategy
        self.assertLess(r["final_rr"], 2.0)
        self.assertGreater(r["rr_lost_to_slippage"], 0)
        self.assertEqual((r["commission_per_lot"], r["rr_lost_to_commission"]), (0.0, 0.0))
        self.assertEqual(r["H1_opposing_before_entry"], 0)              # no opposing zone existed, so the fallback was used

    def test_a_larger_fallback_clears_the_rule_so_the_tool_reports_nothing_refused(self):
        res, table = explain_rejections(strategy(2.6), {"H1": scenario_with_follow_through()}, GOLD, CFG)
        self.assertEqual((len(table), len(res.trades)), (0, 1))
        self.assertIn("No setup was refused", format_explanation(table, 2.0))

    def test_an_opposing_zone_target_is_identified_with_its_own_numbers(self):
        res, table = explain_rejections(strategy(2.0), {"H1": scenario_with_a_demand_zone_below()}, GOLD, CFG)
        self.assertEqual(len(table), 1)
        r = table.iloc[0]
        self.assertEqual(r["tp_source"], "opposing_zone")
        self.assertAlmostEqual(r["tp"], 1976.15, places=2)
        self.assertGreaterEqual(r["raw_rr"], 1.5)                       # the strategy accepts it (its own minimum is 1.5)
        self.assertLess(r["raw_rr"], 2.0)
        self.assertGreaterEqual(r["H1_opposing_before_entry"], 1)
        self.assertAlmostEqual(r["H1_nearest_edge"], 1976.15, places=2)
        self.assertAlmostEqual(r["H1_gross_rr_if_target"], r["raw_rr"], places=9)
        self.assertTrue(r["H1_strategy_would_accept"])

    def test_the_text_report_shows_every_deduction(self):
        _, table = explain_rejections(strategy(2.0), {"H1": scenario_with_follow_through()}, GOLD, CFG)
        text = format_explanation(table, 2.0)
        for needle in ("target from: fallback_rr", "as built by the strategy 2.0000000000", "spread took", "slippage took",
                       "commission took", "short by", "further away", "per 1.0 lot", "opposing zones on H1"):
            self.assertIn(needle, text)

    def test_setups_dropped_before_the_risk_rules_are_reported_with_their_reason(self):
        close_zone = [(1990 + 2 * k, 1992.15 + 2 * k, 1989.85 + 2 * k, 1992.0 + 2 * k) for k in range(4)]      # top about 1998
        quiet = [(2002.4, 2002.6, 2002.2, 2002.4)] * 3                # a few calm bars so the setup can be decided and filled
        df = scenario.to_df(close_zone + scenario.build_sell_scenario() + quiet)
        df["spread"] = 20
        res, table = explain_rejections(strategy(2.0), {"H1": df}, GOLD, CFG)
        self.assertEqual((len(table), len(res.trades)), (0, 0))       # it never reached the risk rules
        self.assertEqual(len(res.discarded), 1)
        d = res.discarded.iloc[0]
        self.assertLess(d["gross_rr"], 1.5)
        self.assertEqual(d["setup"], "sell H1")
        self.assertIn("dropped BEFORE the risk rules", format_discards(res.discarded, 1.5))
        self.assertIn("No setup was dropped", format_discards(pd.DataFrame(), 1.5))

    def test_the_recorder_changes_nothing(self):
        data = {"H1": scenario_with_follow_through()}
        plain = Backtester(strategy(2.0), data, GOLD, CFG).run()
        watched, _ = explain_rejections(strategy(2.0), data, GOLD, CFG)
        self.assertEqual(plain.run_id, watched.run_id)
        self.assertEqual(plain.rejections, watched.rejections)
        pd.testing.assert_frame_equal(plain.trades, watched.trades)


if __name__ == "__main__":
    unittest.main()
