import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import pandas as pd

from sdqm.audit import AuditLog
from sdqm.backtest import BacktestConfig, Backtester
from sdqm.db import Database
from sdqm.execution import DuplicateGuard, EmergencyStop, ExecutionEngine, TradeStateStore
from sdqm.mt5.fake import FakeBroker
from sdqm.risk.daily import DailyLossGuard
from sdqm.settings import Settings, SettingsError
from sdqm.strategies import VERSION_B2_PARAMS, VERSION_B_PARAMS, StrategySignal, VersionBStrategy
from tests.common import GOLD
from tests.test_backtest import Scripted, bar, flat, run, sig as bt_sig
from tests.test_cli import Env, db_at
from tests.test_integration import scenario_with_follow_through
from tests.test_strategies import TEST_PARAMS

_DIRS = []


def tearDownModule():
    for d in _DIRS:
        d.cleanup()


def signal(version="B2", sid="s1", side="buy", sl=3996.0, tp=4012.0):
    return StrategySignal(version, side, 4000.2, sl, tp, sid, "H1", {})


class Rig:
    def __init__(self, approvals, settings=None, **broker_kw):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _DIRS.append(d)
        self.t = [1000.0]
        self.broker = FakeBroker(**broker_kw)
        self.db = Database(":memory:")
        self.guard = DailyLossGuard(2.0, os.path.join(d.name, "g.json"))
        self.engine = ExecutionEngine(self.broker, settings or Settings(), self.guard, EmergencyStop(os.path.join(d.name, "STOP")),
                                      DuplicateGuard(None, 30, clock=lambda: self.t[0]), AuditLog(os.path.join(d.name, "a.jsonl")),
                                      self.db, TradeStateStore(None), confirmations_loader=lambda: {}, approvals_loader=lambda: approvals)

    def next_trade(self):
        self.broker._positions.clear()
        self.t[0] += 100


class VersionB2(unittest.TestCase):
    def test_b2_differs_from_b_only_in_the_fallback_target(self):
        self.assertEqual(VERSION_B_PARAMS["fallback_rr"], 2.0)
        self.assertEqual(VERSION_B2_PARAMS["fallback_rr"], 2.2)
        self.assertEqual({k: v for k, v in VERSION_B_PARAMS.items() if k != "fallback_rr"},
                         {k: v for k, v in VERSION_B2_PARAMS.items() if k != "fallback_rr"})
        b, b2 = VersionBStrategy(), VersionBStrategy(version="B2")
        self.assertEqual((b.version, b2.version, b2.experimental), ("B", "B2", True))
        self.assertEqual(b2.config.fallback_rr, 2.2)
        self.assertEqual(b.config.fallback_rr, 2.0)                    # B is untouched
        d = b2.describe()
        self.assertEqual(d["differences_from_B"][0]["B2"][:4], "2.2R")
        self.assertNotIn("differences_from_B", b.describe())
        with self.assertRaises(ValueError):
            VersionBStrategy(version="C")

    def test_the_same_chart_is_refused_for_b_but_traded_by_b2(self):
        data = {"H1": scenario_with_follow_through()}
        cfg_b = BacktestConfig.for_version("B", entry_tf="H1", warmup_bars=60, session=None, breakeven_at_r=None)
        cfg_b2 = BacktestConfig.for_version("B2", entry_tf="H1", warmup_bars=60, session=None, breakeven_at_r=None)
        rb = Backtester(VersionBStrategy(overrides=TEST_PARAMS), data, GOLD, cfg_b).run()
        r2 = Backtester(VersionBStrategy(overrides=TEST_PARAMS, version="B2"), data, GOLD, cfg_b2).run()
        self.assertEqual((len(rb.trades), rb.rejections), (0, {"plan_reward_risk_below_min": 1}))
        self.assertEqual((len(r2.trades), r2.version, r2.experimental), (1, "B2", True))
        self.assertGreater(r2.trades.iloc[0].r, 1.9)                     # it really cleared 1:2 after costs
        self.assertEqual(r2.trades.iloc[0].setup_id, rb.rejection_log[0]["setup_id"])    # the very same setup

    def test_b2_inherits_the_experimental_management_and_session(self):
        cfg = BacktestConfig.for_version("B2")
        self.assertEqual((cfg.breakeven_at_r, cfg.session), (1.0, (7, 20)))

    def test_b2_needs_its_own_approval(self):
        self.assertEqual(Rig({"B": True}).engine.submit(signal("B2")).status, "blocked")
        self.assertEqual(Rig({"B2": True}).engine.submit(signal("B")).status, "blocked")
        r = Rig({"B2": True})
        self.assertEqual(r.engine.submit(signal("B2")).status, "filled")
        self.assertEqual(len(r.broker.orders), 1)

    def test_breakeven_management_covers_b2(self):
        r = Rig({"B2": True})
        out = r.engine.submit(signal("B2"))
        entry = r.engine.state.get(out.ticket)["entry"]
        r.broker.set_quote(entry + 9.0, entry + 9.2)
        self.assertEqual(len(r.engine.manage_positions()), 1)


class OperatingGates(unittest.TestCase):
    def test_outside_the_trading_window_is_refused_but_a_smoke_test_is_not(self):
        r = Rig({"B2": True}, now=datetime(2026, 11, 5, 22, 30))
        out = r.engine.submit(signal())
        self.assertEqual(out.status, "blocked")
        self.assertIn("outside the trading window", out.reason)
        self.assertEqual(r.db.query("SELECT code FROM rejections")[0]["code"], "outside_session")
        self.assertEqual(len(r.broker.orders), 0)
        self.assertEqual(r.engine.submit(signal(sid="t"), is_test=True).status, "filled")

    def test_the_window_edges(self):
        for hour, expected in ((6, "blocked"), (7, "filled"), (19, "filled"), (20, "blocked")):
            r = Rig({"B2": True}, now=datetime(2026, 11, 5, hour, 30))
            self.assertEqual(r.engine.submit(signal()).status, expected, hour)

    def test_a_wide_spread_blocks_every_trade_including_tests(self):
        r = Rig({"B2": True})
        r.broker.set_quote(4000.0, 4000.6)
        for is_test in (False, True):
            out = r.engine.submit(signal(sid=f"s{is_test}"), is_test=is_test)
            self.assertEqual(out.status, "blocked")
            self.assertIn("wider than the limit", out.reason)
        self.assertEqual(len(r.broker.orders), 0)
        r.broker.set_quote(4000.0, 4000.4)                                # exactly at the limit is allowed
        self.assertEqual(r.engine.submit(signal(sid="ok", sl=3996.0, tp=4012.4)).status, "filled")

    def test_the_daily_trade_cap_counts_real_trades_only_and_resets_the_next_day(self):
        r = Rig({"B2": True}, settings=Settings(max_trades_per_day=1))
        self.assertEqual(r.engine.submit(signal(sid="a")).status, "filled")
        r.next_trade()
        out = r.engine.submit(signal(sid="b"))
        self.assertEqual(out.status, "blocked")
        self.assertIn("daily limit of 1 trades", out.reason)
        self.assertEqual(r.engine.submit(signal(sid="t"), is_test=True).status, "filled")      # tests are neither blocked nor counted
        r.next_trade()
        r.broker.now = datetime(2026, 11, 6, 10, 0)
        self.assertEqual(r.engine.submit(signal(sid="c")).status, "filled")                    # a new trading day

    def test_the_trade_counter_survives_a_restart(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _DIRS.append(d)
        path = os.path.join(d.name, "g.json")
        g = DailyLossGuard(2.0, path)
        now = datetime(2026, 11, 5, 10, 0)
        g.update(now, 10_000)
        g.note_trade_opened(); g.note_trade_opened()
        self.assertEqual(DailyLossGuard(2.0, path).trades_today(now), 2)
        self.assertEqual(DailyLossGuard(2.0, path).trades_today(datetime(2026, 11, 6, 10, 0)), 0)

    def test_settings_validate_the_new_limits(self):
        for kwargs in ({"max_trades_per_day": 0}, {"max_trades_per_day": 5}, {"max_spread_price": 0}):
            with self.assertRaises(SettingsError):
                Settings(**kwargs)
        self.assertEqual(Settings(max_trades_per_day=2, max_spread_price=0.3).max_trades_per_day, 2)
        from sdqm.settings import load_settings
        s = load_settings(env_path="", environ={"MAX_SPREAD_PRICE": "0.25", "MAX_TRADES_PER_DAY": "3"})
        self.assertEqual((s.max_spread_price, s.max_trades_per_day), (0.25, 3))

    def test_the_backtester_applies_the_same_spread_limit(self):
        wide = bar(flat(), 120, spread=500)                      # the decision bar's spread is 0.50
        self.assertEqual(len(run({120: bt_sig()}, wide, max_spread_price=0.40).trades), 0)
        self.assertEqual(len(run({120: bt_sig()}, wide).trades), 1)                      # no limit configured: trades


class Commands(unittest.TestCase):
    def approve(self, e, data):
        os.makedirs(e.environ["CONFIRMATIONS_DIR"], exist_ok=True)
        with open(os.path.join(e.environ["CONFIRMATIONS_DIR"], "approvals.json"), "w") as f:
            json.dump(data, f)

    def test_the_command_line_accepts_b2_for_backtests(self):
        e = Env()
        e.run("download", "--tfs", "M15", "H1", "H4")
        code, text = e.run("backtest", "--version", "B2")
        self.assertEqual(code, 0)
        self.assertIn("EXPERIMENTAL (Version B2)", text)
        runs = db_at(e.environ["DB_PATH"]).backtest_runs()
        self.assertEqual(runs.iloc[0]["version"], "B2")

    def test_trade_with_a_b2_approval_evaluates_only_approved_versions(self):
        e = Env()
        self.approve(e, {"B2": True})
        code, text = e.run("trade", "--once")
        self.assertEqual(code, 0, text)
        self.assertIn("trading (approval-gated demo execution)", text)
        with open(os.path.join(e.environ["STATE_DIR"], "status.json"), encoding="utf-8") as f:
            snap = json.load(f)
        self.assertEqual(sorted(snap["versions"]), ["A", "B2"])
        self.assertEqual(snap["execution"]["allowed_versions"], ["B2"])
        self.assertEqual(len(e.broker.orders), 0)                      # no setup on the random test data

    def test_trade_prints_what_is_approved_and_every_limit_before_it_starts(self):
        e = Env()
        self.approve(e, {"B2": True})
        code, text = e.run("trade", "--once")
        for needle in ("Approved for demo execution: B2", "account 123456 (demo)", "risk 1.0% per trade", "at least 2 after costs",
                       "daily loss 2.0%", "max 4 trades/day", "spread at most 0.4", "07:00 to 20:00 broker time", "stop-loss and take-profit"):
            self.assertIn(needle, text)

    def test_backtest_lists_each_simulated_trade(self):
        from sdqm.cli import format_trades
        r = run({120: bt_sig()}, bar(flat(), 122, high=4013.0))
        text = format_trades(r.trades)
        self.assertIn("BUY  0.24 lots  entry 4000.070", text)
        self.assertIn("(tp)", text)
        self.assertIn("+286.32", text)
        self.assertEqual(format_trades(pd.DataFrame()), "")

    def test_monitor_shows_both_experimental_versions_and_stays_observe_only(self):
        e = Env()
        self.approve(e, {"B2": True})
        code, text = e.run("monitor", "--once")
        with open(os.path.join(e.environ["STATE_DIR"], "status.json"), encoding="utf-8") as f:
            snap = json.load(f)
        self.assertEqual(sorted(snap["versions"]), ["A", "B", "B2"])
        self.assertIn("observe-only", snap["mode"])
        self.assertEqual(len(e.broker.orders), 0)


try:
    from streamlit.testing.v1 import AppTest
except Exception:  # pragma: no cover
    AppTest = None


@unittest.skipIf(AppTest is None, "streamlit not installed")
class DashboardShowsB2(unittest.TestCase):
    PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard", "app.py")

    def test_b2_can_be_selected_on_every_page_without_errors(self):
        import gc
        import streamlit as st
        from tests import test_dashboard as td
        st.cache_resource.clear()
        env, settings, db = td.build_env(True)
        tmp = td._DIRS.pop()                      # this test owns its folder and database, and cleans both up itself
        td._DBS.remove(db)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in env])

        def release():
            st.cache_resource.clear()
            db.close()
            gc.collect()

        self.addCleanup(release)
        os.environ.update(env)
        at = AppTest.from_file(self.PATH, default_timeout=60)
        at.run()
        for page in ("Overview", "Strategy Monitor", "Backtesting", "Trade Monitor"):
            at.sidebar.radio[0].set_value(page)
            at.sidebar.selectbox[0].set_value("B2").run()
            self.assertFalse(at.exception, f"{page}: {at.exception}")
        at.sidebar.radio[0].set_value("Strategy Monitor").run()
        self.assertIn("Version B2", "\n".join(str(e.value) for g in (at.info, at.markdown, at.subheader) for e in g))


if __name__ == "__main__":
    unittest.main()
