import unittest

from sdqm.risk.rules import check_no_size_escalation, check_sl_modification, pre_trade_violations
from sdqm.risk.sizing import plan_trade
from tests.common import COSTS, GOLD, QUOTE

GOOD = plan_trade("buy", QUOTE, 3996.0, 4012.0, 10_000, GOLD, 1.0, 2.0, COSTS)
BAD_RR = plan_trade("buy", QUOTE, 3996.0, 4006.0, 10_000, GOLD, 1.0, 2.0, COSTS)


def check(**over):
    args = dict(plan_result=GOOD, open_positions=0, guard_allows=(True, ""), emergency_active=False, demo_ok=True,
                version_allowed=True, equity=10_000, risk_pct=1.0)
    args.update(over)
    return {v.code for v in pre_trade_violations(**args)}


class RuleTests(unittest.TestCase):
    def test_clean_trade_has_no_violations(self):
        self.assertEqual(check(), set())

    def test_each_rule_blocks_on_its_own(self):
        self.assertEqual(check(emergency_active=True), {"emergency_stop"})
        self.assertEqual(check(demo_ok=False), {"not_demo"})
        self.assertEqual(check(version_allowed=False), {"version_not_allowed"})
        self.assertEqual(check(open_positions=1), {"position_limit"})
        self.assertEqual(check(guard_allows=(False, "locked")), {"daily_limit"})
        self.assertEqual(check(plan_result=BAD_RR), {"plan_reward_risk_below_min"})

    def test_risk_cap_is_rechecked(self):
        self.assertEqual(check(equity=5_000), {"risk_cap_exceeded"})

    def test_several_violations_are_all_reported(self):
        self.assertEqual(check(emergency_active=True, open_positions=2, demo_ok=False),
                         {"emergency_stop", "position_limit", "not_demo"})

    def test_stop_can_be_tightened_but_never_widened_or_removed(self):
        self.assertIsNone(check_sl_modification("buy", 3996.0, 3998.0))
        self.assertIsNone(check_sl_modification("sell", 4004.0, 4002.0))
        self.assertEqual(check_sl_modification("buy", 3996.0, 3994.0).code, "sl_widened")
        self.assertEqual(check_sl_modification("sell", 4004.0, 4006.0).code, "sl_widened")
        self.assertEqual(check_sl_modification("buy", 3996.0, None).code, "sl_removed")
        self.assertEqual(check_sl_modification("buy", 3996.0, 0).code, "sl_removed")

    def test_no_martingale(self):
        self.assertEqual(check_no_size_escalation(True, 100.0, 150.0).code, "size_escalation")
        self.assertIsNone(check_no_size_escalation(True, 100.0, 100.0))
        self.assertIsNone(check_no_size_escalation(True, 100.0, 80.0))
        self.assertIsNone(check_no_size_escalation(False, 100.0, 150.0))


if __name__ == "__main__":
    unittest.main()
