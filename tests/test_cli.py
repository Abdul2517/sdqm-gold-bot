import os
import tempfile
import unittest
from datetime import datetime

from sdqm.cli import main
from sdqm.db import Database
from sdqm.mt5.fake import FakeBroker
from sdqm.runtime import read_status
from tests.helpers import make_candles, resample

_DIRS = []
_DBS = []


def db_at(path):
    db = Database(path)
    _DBS.append(db)
    return db


def tearDownModule():
    for db in _DBS:
        db.close()
    for d in _DIRS:
        d.cleanup()


class Env:
    def __init__(self, **extra):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _DIRS.append(d)
        self.d = d.name
        self.environ = {"DB_PATH": os.path.join(self.d, "data", "t.db"), "STATE_DIR": os.path.join(self.d, "state"),
                        "LOG_DIR": os.path.join(self.d, "logs"), "CONFIRMATIONS_DIR": os.path.join(self.d, "conf"),
                        "EMERGENCY_STOP_PATH": os.path.join(self.d, "STOP"), **extra}
        self.lines, self.broker, self.calls = [], FakeBroker(now=datetime(2026, 3, 20)), 0
        m15 = make_candles(500, "M15", start="2026-01-05 00:00")
        for tf, df in (("M15", m15), ("H1", resample(m15, "1h")), ("H4", resample(m15, "4h"))):
            self.broker.history[tf], self.broker.frames[tf] = df, df

    def factory(self, settings):
        self.calls += 1
        return self.broker

    def run(self, *argv):
        self.lines.clear()
        code = main(["--env-file", "", *argv], broker_factory=self.factory, out=self.lines.append, environ=self.environ)
        return code, "\n".join(self.lines)


class CliTests(unittest.TestCase):
    def test_check_reports_that_live_trading_is_disabled(self):
        code, text = Env().run("check")
        self.assertEqual(code, 0)
        self.assertIn("DISABLED", text)
        self.assertIn("nothing (default)", text)

    def test_loosened_risk_limits_are_refused(self):
        code, text = Env(RISK_PER_TRADE_PCT="5").run("check")
        self.assertEqual(code, 1)
        self.assertIn("Configuration error", text)
        self.assertEqual(Env(ALLOW_LIVE="true").run("check")[0], 1)

    def test_status_lists_the_unresolved_version_a_rules(self):
        code, text = Env().run("status")
        self.assertIn("BLOCKED", text)
        self.assertIn("U10", text)
        self.assertEqual(text.count("  U"), 15)

    def test_download_stores_history_and_the_symbol_specification(self):
        e = Env()
        code, text = e.run("download", "--tfs", "M15", "H1", "H4")
        self.assertEqual(code, 0)
        db = db_at(e.environ["DB_PATH"])
        self.assertEqual(db.count("candles", "tf='M15'"), 500)
        self.assertIsNotNone(db.get_meta("symbol_spec:XAUUSD"))
        self.assertIn("quality", text)
        self.assertEqual(e.run("coverage")[0], 0)

    def test_coverage_with_nothing_stored(self):
        self.assertIn("No history stored", Env().run("coverage")[1])

    def test_backtest_needs_data_and_the_real_specification(self):
        e = Env()
        code, text = e.run("backtest")
        self.assertEqual(code, 1)
        self.assertIn("No stored candles", text)
        e.run("download", "--tfs", "M15", "H1", "H4")
        db_at(e.environ["DB_PATH"]).execute("DELETE FROM meta WHERE key LIKE 'symbol_spec:%'")
        code, text = e.run("backtest")
        self.assertEqual(code, 1)
        self.assertIn("--assume-gold-spec", text)

    def test_version_a_backtest_is_blocked_and_produces_no_numbers(self):
        e = Env()
        e.run("download", "--tfs", "M15", "H1", "H4")
        code, text = e.run("backtest", "--version", "A")
        self.assertEqual(code, 0)
        self.assertIn("BLOCKED", text)
        self.assertNotIn("win rate", text)
        run = db_at(e.environ["DB_PATH"]).backtest_runs().iloc[0]
        self.assertEqual((run["version"], run["status"]), ("A", "blocked"))

    def test_version_b_backtest_runs_is_saved_and_labelled_experimental(self):
        e = Env()
        e.run("download", "--tfs", "M15", "H1", "H4")
        code, text = e.run("backtest", "--version", "B", "--label", "unit")
        self.assertEqual(code, 0)
        self.assertIn("EXPERIMENTAL", text)
        self.assertIn("trades", text)
        runs = db_at(e.environ["DB_PATH"]).backtest_runs()
        self.assertEqual((len(runs), runs.iloc[0]["version"], runs.iloc[0]["status"]), (1, "B", "completed"))

    def test_validate_prints_both_periods(self):
        e = Env()
        e.run("download", "--tfs", "M15", "H1", "H4")
        code, text = e.run("validate", "--version", "B", "--mode", "oos")
        self.assertEqual(code, 0)
        self.assertIn("in-sample", text)
        self.assertIn("out-of-sample", text)
        self.assertIn("No parameters are optimised", text)

    def test_validate_accepts_a_start_date(self):
        e = Env()
        e.run("download", "--tfs", "M15", "H1", "H4")
        code, text = e.run("validate", "--version", "B", "--mode", "oos", "--start", "2026-01-12")
        self.assertEqual(code, 0)
        self.assertIn("out-of-sample", text)

    def test_trade_refuses_without_approval_and_never_touches_the_broker(self):
        e = Env()
        code, text = e.run("trade", "--once")
        self.assertEqual(code, 2)
        self.assertIn("NOT approved", text)
        self.assertEqual((e.calls, len(e.broker.orders)), (0, 0))

    def test_monitor_once_records_status_and_cannot_send_orders(self):
        e = Env()
        code, text = e.run("monitor", "--once")
        self.assertEqual(code, 0)
        self.assertIn("observe-only", text)
        snap = read_status(os.path.join(e.environ["STATE_DIR"], "status.json"))
        self.assertTrue(snap["connected"])
        self.assertEqual(snap["last_evaluation"]["A"]["status"], "blocked")
        self.assertEqual(len(e.broker.orders), 0)

    def test_connection_problems_are_explained_not_dumped_as_a_traceback(self):
        e = Env()
        e.factory = lambda settings: (_ for _ in ()).throw(RuntimeError("terminal not found"))
        for cmd in (("download",), ("monitor", "--once")):
            code, text = e.run(*cmd)
            self.assertEqual(code, 3)
            self.assertIn("Cannot connect to MetaTrader 5: terminal not found", text)

    def test_a_real_account_is_refused_by_the_command_line_too(self):
        e = Env()
        e.broker.trade_mode = 2
        code, text = e.run("download")
        self.assertEqual(code, 3)
        self.assertIn("not a demo account", text)

    def test_emergency_stop_and_release(self):
        e = Env()
        self.assertEqual(e.run("emergency-stop", "--reason", "test")[0], 0)
        self.assertTrue(os.path.exists(e.environ["EMERGENCY_STOP_PATH"]))
        self.assertEqual(e.run("clear-stop")[0], 1)                      # needs --yes
        self.assertTrue(os.path.exists(e.environ["EMERGENCY_STOP_PATH"]))
        self.assertEqual(e.run("clear-stop", "--yes")[0], 0)
        self.assertFalse(os.path.exists(e.environ["EMERGENCY_STOP_PATH"]))


if __name__ == "__main__":
    unittest.main()
