import gc
import json
import logging
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

from tests import scenario as selftest
from dashboard import data_access as da
from sdqm.audit import AuditLog
from sdqm.backtest import BacktestConfig, Backtester
from sdqm.backtest.engine import save_result
from sdqm.data import CandleStore
from sdqm.db import Database
from sdqm.execution import DuplicateGuard, EmergencyStop
from sdqm.mt5.fake import FakeBroker
from sdqm.risk.daily import DailyLossGuard
from sdqm.runtime import MonitorService
from sdqm.settings import Settings
from sdqm.strategies import VersionAStrategy, VersionBStrategy
from tests.common import GOLD
from tests.test_backtest import Scripted, bar, flat, sig
from tests.test_strategies import TEST_PARAMS

try:
    from streamlit.testing.v1 import AppTest
except Exception:  # pragma: no cover
    AppTest = None

logging.disable(logging.WARNING)      # Streamlit's "missing ScriptRunContext" bare-mode warnings are noise in tests
_DIRS = []
_DBS = []


def tearDownModule():
    logging.disable(logging.NOTSET)
    try:
        import streamlit as st
        st.cache_resource.clear()
    except Exception:
        pass
    for db in _DBS:
        db.close()
    gc.collect()
    for d in _DIRS:
        d.cleanup()


def build_env(populated=True):
    d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    _DIRS.append(d)
    root = d.name
    env = {"DB_PATH": os.path.join(root, "data", "t.db"), "STATE_DIR": os.path.join(root, "state"), "LOG_DIR": os.path.join(root, "logs"),
           "CONFIRMATIONS_DIR": os.path.join(root, "conf"), "EMERGENCY_STOP_PATH": os.path.join(root, "STOP"), "SDQM_ENV_FILE": ""}
    settings = Settings(db_path=env["DB_PATH"], state_dir=env["STATE_DIR"], log_dir=env["LOG_DIR"], confirmations_dir=env["CONFIRMATIONS_DIR"])
    os.makedirs(settings.confirmations_dir)
    db = Database(settings.db_path)
    _DBS.append(db)
    if populated:
        scenario = selftest.to_df(selftest.build_sell_scenario())
        broker = FakeBroker()
        broker.frames["H1"] = scenario
        broker.set_quote(2002.4, 2002.6)
        svc = MonitorService(broker, settings, db, [VersionAStrategy(), VersionBStrategy(overrides={**TEST_PARAMS, "fallback_rr": 2.6})],
                             DailyLossGuard(2.0), EmergencyStop(env["EMERGENCY_STOP_PATH"]), AuditLog(settings.audit_path),
                             store=CandleStore(db), entry_tf="H1", dup=DuplicateGuard(None))
        svc.cycle()
        res = Backtester(Scripted({120: sig()}), {"M15": bar(flat(), 122, high=4013.0)}, GOLD,
                         BacktestConfig.for_version("B", entry_tf="M15", warmup_bars=100, lookback_bars=200, session=None)).run("fixture")
        save_result(db, res)
        blocked = Backtester(VersionAStrategy(), {"M15": flat()}, GOLD, BacktestConfig.for_version("A", entry_tf="M15")).run("fixture A")
        save_result(db, blocked)
        db.record_trade(ticket=1, version="B", profit=-10.0, is_test=True)
        db.record_trade(ticket=2, version="B", profit=40.0, close_time=datetime.now(timezone.utc).isoformat())
    return env, settings, db


class DataAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env, cls.settings, cls.db = build_env()
        with open(cls.settings.status_path, encoding="utf-8") as f:
            cls.status = json.load(f)

    def test_connection_states(self):
        self.assertEqual(da.connection_state(None)[1], "none")
        self.assertEqual(da.connection_state(self.status)[1], "ok")
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        self.assertEqual(da.connection_state(self.status, now=later)[1], "warn")
        self.assertEqual(da.connection_state({**self.status, "connected": False})[1], "bad")

    def test_daily_pnl(self):
        self.assertEqual(da.daily_pnl(self.status), 0.0)
        self.assertIsNone(da.daily_pnl(None))

    def test_test_trades_are_kept_out_of_actual_results(self):
        self.assertEqual(len(da.actual_trades(self.db)), 1)
        self.assertEqual(len(da.test_trades(self.db)), 1)

    def test_signals_show_zone_qm_level_and_experimental_flag(self):
        s = da.signals_with_info(self.db, "B")
        self.assertEqual(len(s), 1)
        self.assertNotEqual(s.iloc[0]["zone"], "")
        self.assertIsNotNone(s.iloc[0]["qm_level"])
        self.assertEqual(len(da.signals_with_info(self.db, "A")), 0)

    def test_backtest_table_labels_origin_and_blocked_runs(self):
        t = da.backtest_table(self.db)
        self.assertEqual(set(t["status"]), {"completed", "blocked"})
        self.assertEqual(t[t["version"] == "B"].iloc[0]["origin"], "SIMULATED + EXPERIMENTAL")
        blocked = t[t["status"] == "blocked"].iloc[0]
        self.assertTrue(pd.isna(blocked["win_rate_pct"]))

    def test_equity_and_drawdown(self):
        e = da.equity_drawdown(pd.DataFrame({"time": ["2026-01-01", "2026-01-02", "2026-01-03"], "equity": [100, 120, 90]}))
        self.assertAlmostEqual(e["drawdown_pct"].iloc[-1], 25.0)
        self.assertTrue(da.equity_drawdown(pd.DataFrame()).empty)

    def test_candles_and_health_and_daily_report(self):
        c = da.recent_candles(self.db, "XAUUSD", "H1", 50)
        self.assertEqual(len(c), 50)
        self.assertTrue(c["time"].is_monotonic_increasing)
        h = da.system_health(self.settings, self.status, self.db)
        self.assertGreater(h["rows_candles"], 0)
        self.assertEqual(h["emergency_stop"], "off")
        rep, md = da.daily_report(self.db, datetime.now(timezone.utc).date().isoformat())
        self.assertEqual(rep["actual_trades_closed"], 1)
        self.assertIn("Version B figures are never mixed", md)

    def test_rejection_reasons_and_audit(self):
        self.assertIsInstance(da.rejection_reasons(self.db), pd.DataFrame)
        self.assertIsInstance(da.audit_tail(self.settings.audit_path), pd.DataFrame)
        self.assertTrue(da.audit_tail("/nonexistent").empty)


@unittest.skipIf(AppTest is None, "streamlit not installed")
class DashboardAppTests(unittest.TestCase):
    PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard", "app.py")

    def start(self, populated=True):
        import streamlit as st
        st.cache_resource.clear()
        env, settings, db = build_env(populated)
        for k, v in env.items():
            os.environ[k] = v
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in env])
        at = AppTest.from_file(self.PATH, default_timeout=60)
        at.run()
        return at, env

    @staticmethod
    def texts(at):
        out = []
        for group in (at.markdown, at.info, at.warning, at.error, at.success, at.caption, at.subheader):
            out += [str(e.value) for e in group]
        out += [f"{m.label}: {m.value}" for m in at.metric]
        return "\n".join(out)

    def test_every_page_renders_without_an_exception(self):
        at, _ = self.start()
        self.assertFalse(at.exception, at.exception)
        for page in ("Overview", "Market Monitor", "Strategy Monitor", "Trade Monitor", "Risk Management", "Backtesting", "Logs and Reports"):
            at.sidebar.radio[0].set_value(page).run()
            self.assertFalse(at.exception, f"{page}: {at.exception}")

    def test_every_page_renders_with_an_empty_database(self):
        at, _ = self.start(populated=False)
        for page in ("Overview", "Market Monitor", "Strategy Monitor", "Trade Monitor", "Risk Management", "Backtesting", "Logs and Reports"):
            at.sidebar.radio[0].set_value(page).run()
            self.assertFalse(at.exception, f"{page}: {at.exception}")

    def test_the_demo_only_banner_and_origin_labels_are_always_visible(self):
        at, _ = self.start()
        t = self.texts(at)
        self.assertIn("Live trading is disabled", t)
        for label in ("ACTUAL", "SIMULATED", "EXPERIMENTAL"):
            self.assertIn(label, t)
        self.assertIn("NOT approved", t)

    def test_version_a_is_shown_as_disabled_with_its_unresolved_items(self):
        at, _ = self.start()
        at.sidebar.radio[0].set_value("Strategy Monitor")
        at.sidebar.selectbox[0].set_value("A").run()
        t = self.texts(at)
        self.assertIn("Version A is DISABLED", t)
        self.assertIn("UNRESOLVED", t)
        self.assertFalse(at.exception)

    def test_version_b_page_is_labelled_experimental(self):
        at, _ = self.start()
        at.sidebar.radio[0].set_value("Strategy Monitor").run()
        self.assertIn("EXPERIMENTAL", self.texts(at))

    def test_the_emergency_stop_button_creates_the_stop_file(self):
        at, env = self.start()
        at.sidebar.radio[0].set_value("Risk Management").run()
        self.assertFalse(os.path.exists(env["EMERGENCY_STOP_PATH"]))
        [b for b in at.button if "ACTIVATE EMERGENCY STOP" in b.label][0].click().run()
        self.assertTrue(os.path.exists(env["EMERGENCY_STOP_PATH"]))
        self.assertFalse(at.exception)

    def test_backtesting_page_shows_a_run_and_a_blocked_run(self):
        at, _ = self.start()
        at.sidebar.radio[0].set_value("Backtesting").run()
        self.assertIn("SIMULATED", self.texts(at))
        self.assertFalse(at.exception)
        at.selectbox[-1].select_index(1).run() if len(at.selectbox) > 3 else None
        self.assertFalse(at.exception)


if __name__ == "__main__":
    unittest.main()
