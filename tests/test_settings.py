import os
import tempfile
import unittest

from sdqm.settings import LIVE_TRADING_ENABLED, Settings, SettingsError, load_settings, parse_env_file


class SettingsTests(unittest.TestCase):
    def test_defaults_match_master_plan(self):
        s = Settings()
        self.assertEqual((s.risk_per_trade_pct, s.min_reward_risk, s.max_daily_loss_pct, s.max_open_positions),
                         (1.0, 2.0, 2.0, 1))

    def test_live_trading_is_a_constant_false(self):
        self.assertFalse(LIVE_TRADING_ENABLED)

    def test_password_not_in_repr(self):
        s = Settings(mt5_login=1, mt5_password="hunter2")
        self.assertNotIn("hunter2", repr(s))

    def test_limits_cannot_be_loosened(self):
        for kwargs in ({"risk_per_trade_pct": 1.5}, {"risk_per_trade_pct": 0}, {"min_reward_risk": 1.5},
                       {"max_daily_loss_pct": 3.0}, {"max_open_positions": 2}, {"slippage_estimate": -1},
                       {"day_reset_hour": 24}):
            with self.assertRaises(SettingsError, msg=str(kwargs)):
                Settings(**kwargs)

    def test_limits_can_be_tightened(self):
        s = Settings(risk_per_trade_pct=0.5, min_reward_risk=2.5, max_daily_loss_pct=1.0)
        self.assertEqual(s.risk_per_trade_pct, 0.5)

    def test_load_from_environment(self):
        s = load_settings(env_path="", environ={"MT5_LOGIN": "123", "MT5_PASSWORD": "pw", "MT5_SERVER": "srv",
                                                "SYMBOL": "XAUUSDm", "RISK_PER_TRADE_PCT": "0.5"})
        self.assertEqual((s.mt5_login, s.mt5_password, s.mt5_server, s.symbol, s.risk_per_trade_pct),
                         (123, "pw", "srv", "XAUUSDm", 0.5))

    def test_env_file_parsing_and_environment_wins(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            with open(p, "w") as f:
                f.write('# comment\nMT5_LOGIN=111\nMT5_SERVER="Exness-Trial"\n\nSYMBOL=XAUUSD\n')
            self.assertEqual(parse_env_file(p)["MT5_SERVER"], "Exness-Trial")
            s = load_settings(env_path=p, environ={"MT5_LOGIN": "222"})
            self.assertEqual((s.mt5_login, s.mt5_server), (222, "Exness-Trial"))

    def test_missing_env_file_is_fine(self):
        self.assertEqual(load_settings(env_path="does_not_exist.env", environ={}).symbol, "XAUUSD")

    def test_live_flag_is_refused(self):
        for key in ("ALLOW_LIVE", "LIVE_TRADING"):
            with self.assertRaises(SettingsError):
                load_settings(env_path="", environ={key: "true"})

    def test_bad_number_is_a_clear_error(self):
        with self.assertRaises(SettingsError):
            load_settings(env_path="", environ={"RISK_PER_TRADE_PCT": "abc"})


if __name__ == "__main__":
    unittest.main()
