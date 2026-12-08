import unittest

import pandas as pd

from sdqm.db import Database


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")

    def test_schema_is_created_with_a_version(self):
        self.assertEqual(self.db.query("SELECT value FROM meta WHERE key='schema_version'")[0]["value"], "1")
        for table in ("candles", "setups", "signals", "orders", "trades", "rejections", "risk_events", "errors",
                      "daily_risk", "backtest_runs", "backtest_trades", "backtest_equity"):
            self.assertEqual(self.db.count(table), 0, table)

    def test_journal_records(self):
        self.db.record_setup("B", "XAUUSD", "H1", "sell", "s1", "detected", "", {"zone": [1, 2]})
        self.db.record_setup("B", "XAUUSD", "H1", "sell", "s1", "detected", "", {"zone": [1, 2]})  # same setup again
        self.assertEqual(self.db.count("setups"), 1)
        self.db.record_signal("B", "sell", 4000.0, 4010.0, 3980.0, "s1", "detected-not-executed", "demo execution disabled")
        self.db.record_signal("B", "sell", 4000.0, 4010.0, 3980.0, "s1", "again")
        self.assertEqual(self.db.count("signals"), 1)
        self.db.record_rejection("B", "s1", "plan_min_lot_exceeds_risk", "too small", {"lot": 0.01})
        self.db.record_risk_event("daily_lock", "2026-11-05", {"loss_pct": 2.0})
        self.db.record_error("mt5", "disconnected")
        self.db.upsert_daily_risk("2026-11-05", 10_000, 0.5, False)
        self.db.upsert_daily_risk("2026-11-05", 10_000, 2.0, True)
        row = self.db.query("SELECT * FROM daily_risk")[0]
        self.assertEqual((row["loss_pct"], row["locked"]), (2.0, 1))
        for t in ("rejections", "risk_events", "errors"):
            self.assertEqual(self.db.count(t), 1)

    def test_orders_and_trades_keep_test_flag(self):
        self.db.record_order("B", "TEST-1", "buy", 0.01, 4000.0, 3990.0, 4020.0, "filled", 10009, 5, is_test=True)
        self.db.record_trade(ticket=5, version="B", side="buy", profit=-10.0, is_test=True)
        self.db.record_trade(ticket=6, version="B", side="buy", profit=25.0)
        self.assertEqual(self.db.count("trades", "is_test=0"), 1)
        self.assertEqual(self.db.count("orders", "is_test=1"), 1)

    def test_backtest_round_trip(self):
        trades = pd.DataFrame({"entry_time": pd.to_datetime(["2026-01-05 10:00"]), "exit_time": pd.to_datetime(["2026-01-05 11:00"]),
                               "side": ["buy"], "lots": [0.1], "entry": [4000.0], "exit": [4010.0], "sl": [3995.0], "tp": [4010.0],
                               "pnl": [100.0], "r": [2.0], "exit_reason": ["tp"], "session": ["London"], "vol_regime": ["mid"],
                               "trend_regime": ["trending"], "setup_id": ["x"]})
        equity = pd.DataFrame({"time": pd.to_datetime(["2026-01-05 10:00", "2026-01-05 11:00"]), "equity": [10_000.0, 10_100.0]})
        self.db.save_backtest("run1", "B", "test", {"a": 1}, "fp", "completed", {"trades": 1}, "note", trades, equity)
        run = self.db.backtest_run("run1")
        self.assertEqual((run["version"], run["summary"]["trades"], run["config"]["a"]), ("B", 1, 1))
        self.assertEqual(len(self.db.backtest_trades("run1")), 1)
        self.assertEqual(self.db.backtest_equity("run1")["equity"].iloc[-1], 10_100.0)
        self.db.save_backtest("run1", "B", "test", {"a": 1}, "fp", "completed", {"trades": 1}, "note", trades, equity)  # re-save replaces
        self.assertEqual(len(self.db.backtest_trades("run1")), 1)
        self.assertEqual(len(self.db.backtest_runs()), 1)


if __name__ == "__main__":
    unittest.main()
