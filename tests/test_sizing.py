import random
import unittest

from sdqm.risk.sizing import CostModel, Quote, plan_trade
from tests.common import COSTS, GOLD, QUOTE


class SizingTests(unittest.TestCase):
    def test_buy_uses_ask_and_sizes_to_one_percent(self):
        r = plan_trade("buy", QUOTE, 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS)
        self.assertTrue(r.ok, r.reason)
        p = r.plan
        self.assertEqual(p.entry, 4000.2)
        self.assertAlmostEqual(p.loss_per_lot, 425.0)       # (4.2 + 0.05 slippage) x 100
        self.assertEqual(p.lots, 0.23)
        self.assertAlmostEqual(p.risk_money, 97.75)
        self.assertLessEqual(p.risk_money, 100.0)
        self.assertGreaterEqual(p.reward_risk, 2.0)

    def test_sell_uses_bid(self):
        r = plan_trade("sell", QUOTE, 4004.0, 3988.0, 10_000, GOLD, 1.0, 2.0, COSTS)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.plan.entry, 4000.0)
        self.assertEqual(r.plan.lots, 0.24)
        self.assertAlmostEqual(r.plan.risk_money, 97.2)

    def test_spread_is_inside_the_risk_for_a_buy(self):
        wide = plan_trade("buy", Quote(4000.0, 4000.6), 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS)
        tight = plan_trade("buy", Quote(4000.0, 4000.1), 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS)
        self.assertLess(wide.plan.lots, tight.plan.lots)

    def test_reward_below_one_to_two_is_rejected(self):
        r = plan_trade("buy", QUOTE, 3996.0, 4006.0, 10_000, GOLD, 1.0, 2.0, COSTS)
        self.assertFalse(r.ok)
        self.assertEqual(r.code, "reward_risk_below_min")

    def test_commission_lowers_the_ratio(self):
        a = plan_trade("buy", QUOTE, 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, CostModel(0.05, 0.0))
        b = plan_trade("buy", QUOTE, 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, CostModel(0.05, 7.0))
        self.assertLess(b.plan.reward_risk, a.plan.reward_risk)

    def test_reward_eaten_by_commission_is_rejected(self):
        r = plan_trade("buy", QUOTE, 3996.0, 4000.3, 10_000, GOLD, 1.0, 2.0, CostModel(0.0, 50.0))
        self.assertFalse(r.ok)
        self.assertEqual(r.code, "no_reward")

    def test_minimum_lot_above_risk_is_rejected_not_forced(self):
        r = plan_trade("buy", QUOTE, 3996.0, 4012.0, 100, GOLD, 1.0, 2.0, COSTS)
        self.assertFalse(r.ok)
        self.assertEqual(r.code, "min_lot_exceeds_risk")
        self.assertIn("smallest lot", r.reason)

    def test_size_follows_current_equity(self):
        lots = {e: plan_trade("buy", QUOTE, 3996.0, 4012.0, e, GOLD, 1.0, 2.0, COSTS).plan.lots
                for e in (5_000, 10_000, 20_000)}
        self.assertEqual(lots, {5_000: 0.11, 10_000: 0.23, 20_000: 0.47})

    def test_invalid_input_is_rejected(self):
        self.assertEqual(plan_trade("buy", QUOTE, 4005.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS).code, "invalid_levels")
        self.assertEqual(plan_trade("sell", QUOTE, 3996.0, 3988.0, 10_000, GOLD, 1.0, 2.0, COSTS).code, "invalid_levels")
        self.assertEqual(plan_trade("buy", QUOTE, None, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS).code, "missing_sl_tp")
        self.assertEqual(plan_trade("hold", QUOTE, 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS).code, "bad_side")
        self.assertEqual(plan_trade("buy", QUOTE, 3996.0, 4012.0, 0, GOLD, 1.0, 2.0, COSTS).code, "invalid_equity")

    def test_volume_is_capped_at_broker_maximum(self):
        r = plan_trade("buy", QUOTE, 3996.0, 4012.0, 1e9, GOLD, 1.0, 2.0, COSTS)
        self.assertTrue(r.ok)
        self.assertEqual(r.plan.lots, 200)

    def test_risk_cap_holds_on_random_inputs(self):
        rng = random.Random(7)
        accepted = 0
        for _ in range(600):
            equity = rng.uniform(300, 80_000)
            side = rng.choice(("buy", "sell"))
            q = Quote(bid=4000.0, ask=4000.0 + rng.uniform(0.05, 0.6))
            entry = q.ask if side == "buy" else q.bid
            sl_d, tp_d = rng.uniform(0.5, 15), rng.uniform(0.5, 40)
            sl = entry - sl_d if side == "buy" else entry + sl_d
            tp = entry + tp_d if side == "buy" else entry - tp_d
            costs = CostModel(rng.uniform(0, 0.2), rng.choice((0.0, 3.5, 7.0)))
            r = plan_trade(side, q, sl, tp, equity, GOLD, 1.0, 2.0, costs)
            if r.ok:
                accepted += 1
                self.assertLessEqual(r.plan.risk_money, equity * 0.01 + 1e-9)
                self.assertGreaterEqual(r.plan.reward_risk, 2.0 - 1e-9)
                self.assertAlmostEqual(r.plan.lots / 0.01, round(r.plan.lots / 0.01), places=6)
                self.assertGreaterEqual(r.plan.lots, 0.01)
            else:
                self.assertIn(r.code, {"reward_risk_below_min", "min_lot_exceeds_risk", "no_reward"})
        self.assertGreater(accepted, 20)


if __name__ == "__main__":
    unittest.main()
