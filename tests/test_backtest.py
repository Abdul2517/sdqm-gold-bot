import unittest

import pandas as pd

from sdqm.backtest import BacktestConfig, Backtester, compute_metrics, in_out_of_sample, walk_forward
from sdqm.backtest.engine import save_result
from sdqm.backtest.metrics import reliability_note, session_of
from sdqm.db import Database
from sdqm.strategies import VersionAStrategy
from sdqm.strategies.base import Evaluation, StrategySignal
from tests.common import GOLD
from tests.helpers import resample

START = pd.Timestamp("2026-01-05 00:00")
STEP = pd.Timedelta(minutes=15)


def flat(n=400, price=4000.0, spread=20):
    t = pd.date_range(START, periods=n, freq="15min")
    return pd.DataFrame({"time": t, "open": price, "high": price + 0.1, "low": price - 0.1, "close": price,
                         "tick_volume": 100, "spread": spread, "real_volume": 0})


def bar(df, i, **kw):
    for k, v in kw.items():
        df.loc[i, k] = v
    return df


def sig(side="buy", sl=3996.0, tp=4012.0, sid="t1"):
    entry = 4000.0
    return StrategySignal("B", side, entry, sl, tp, sid, "M15", {})


class Scripted:
    """Test double: emits the scripted signal when the last closed entry bar is the given index."""
    version, experimental = "B", True

    def __init__(self, script, extra=()):
        self.script, self.extra, self.checks = script, tuple(extra), []

    def required_timeframes(self):
        return ("M15",) + self.extra

    def evaluate(self, data, seen=frozenset()):
        last = data["M15"]["time"].iloc[-1]
        now = last + STEP
        for tf, df in data.items():
            width = {"M15": 15, "H1": 60, "H4": 240}[tf]
            self.checks.append(df["time"].iloc[-1] + pd.Timedelta(minutes=width) <= now)
        i = int((last - START) / STEP)
        s = self.script.get(i)
        if s and s.setup_id not in seen:
            return Evaluation("B", "signal", [s], [], experimental=True)
        return Evaluation("B", "no_setup", [], [], experimental=True)

    def describe(self):
        return {}


def run(script, df, cfg=None, extra_data=None, **cfg_kw):
    cfg = cfg or BacktestConfig(entry_tf="M15", warmup_bars=100, lookback_bars=200, **cfg_kw)
    data = {"M15": df} | (extra_data or {})
    return Backtester(Scripted(script, tuple(k for k in (extra_data or {}))), data, GOLD, cfg).run()


class Fills(unittest.TestCase):
    def test_buy_take_profit_fills_at_the_next_open_and_pays_the_exact_amount(self):
        df = bar(flat(), 122, high=4013.0)
        r = run({120: sig()}, df)
        self.assertEqual(len(r.trades), 1)
        t = r.trades.iloc[0]
        self.assertEqual(t.entry_time, START + 121 * STEP)                 # next bar, not the signal bar
        self.assertAlmostEqual(t.entry, 4000.07)                           # open + spread 0.02 + slippage 0.05
        self.assertEqual((t.exit, t.exit_reason, t.lots), (4012.0, "tp", 0.24))
        self.assertAlmostEqual(t.pnl, 286.32, places=2)
        self.assertAlmostEqual(r.equity["equity"].iloc[-1], 10_286.32, places=2)

    def test_buy_stop_loss_and_slippage(self):
        r = run({120: sig()}, bar(flat(), 122, low=3995.0))
        t = r.trades.iloc[0]
        self.assertEqual((t.exit_reason, round(t.exit, 2)), ("sl", 3995.95))
        self.assertAlmostEqual(t.pnl, -98.88, places=2)
        self.assertAlmostEqual(t.r, -98.88 / 97.68, places=3)

    def test_stop_wins_when_both_levels_are_inside_one_bar(self):
        r = run({120: sig()}, bar(flat(), 122, high=4013.0, low=3995.0))
        self.assertEqual(r.trades.iloc[0].exit_reason, "sl")

    def test_gap_through_the_stop_fills_at_the_open_so_the_loss_exceeds_the_plan(self):
        r = run({120: sig()}, bar(flat(), 122, open=3990.0, high=3991.0, low=3989.0, close=3990.0))
        t = r.trades.iloc[0]
        self.assertAlmostEqual(t.exit, 3989.95)
        self.assertLess(t.r, -1.2)

    def test_sell_uses_bid_to_enter_and_ask_to_exit(self):
        s = sig("sell", 4004.0, 3988.0)
        win = run({120: s}, bar(flat(), 122, low=3987.9)).trades.iloc[0]
        self.assertAlmostEqual(win.entry, 3999.95)
        self.assertEqual((win.exit, win.exit_reason), (3988.0, "tp"))
        self.assertAlmostEqual(win.pnl, 286.8, places=2)
        loss = run({120: s}, bar(flat(), 122, high=4004.0)).trades.iloc[0]       # 4004.0 + 0.02 spread reaches the stop
        self.assertEqual(loss.exit_reason, "sl")
        self.assertAlmostEqual(loss.exit, 4004.05)

    def test_the_real_bar_spread_is_used_and_zero_falls_back_to_the_default(self):
        wide = run({120: sig()}, bar(flat(), 121, spread=500)).trades.iloc[0]
        self.assertAlmostEqual(wide.entry, 4000.0 + 0.5 + 0.05)
        none = run({120: sig()}, flat(spread=0)).trades.iloc[0]
        self.assertAlmostEqual(none.entry, 4000.0 + 0.30 + 0.05)

    def test_commission_is_charged_per_lot(self):
        a = run({120: sig()}, bar(flat(), 122, high=4013.0)).trades.iloc[0].pnl
        b = run({120: sig()}, bar(flat(), 122, high=4013.0), commission_per_lot=7.0).trades.iloc[0].pnl
        self.assertAlmostEqual(a - b, 7.0 * 0.24)

    def test_a_position_still_open_at_the_end_is_closed_and_flagged(self):
        r = run({120: sig()}, flat(130))
        self.assertEqual(r.trades.iloc[0].exit_reason, "end_of_data")

    def test_breakeven_only_tightens_and_then_exits_near_the_entry(self):
        df = bar(bar(flat(), 122, high=4004.5), 123, low=3999.9)
        r = run({120: sig()}, df, breakeven_at_r=1.0)
        t = r.trades.iloc[0]
        self.assertEqual(t.exit_reason, "breakeven")
        # the stop sits at the entry (4000.07, which includes the spread) but the next bar opens at the bid 4000.0:
        # that is a gap through the stop, so it fills at the open minus slippage
        self.assertAlmostEqual(t.exit, 4000.0 - 0.05)
        self.assertGreater(t.pnl, -5)
        self.assertEqual(run({120: sig()}, df).trades.iloc[0].exit_reason, "end_of_data")   # without breakeven the trade stays open

    def test_time_stop(self):
        r = run({120: sig()}, flat(), max_hold_bars=5)
        self.assertEqual(r.trades.iloc[0].exit_reason, "time")


class Rules(unittest.TestCase):
    def test_one_position_at_a_time(self):
        r = run({120: sig(sid="a"), 123: sig(sid="b")}, flat())
        self.assertEqual(len(r.trades), 1)

    def test_two_losses_then_the_daily_budget_blocks_the_third_trade(self):
        df = bar(bar(flat(), 122, low=3995.0), 127, low=3995.0)
        r = run({120: sig(sid="a"), 125: sig(sid="b"), 130: sig(sid="c")}, df)
        self.assertEqual(len(r.trades), 2)
        self.assertEqual(r.rejections.get("daily_limit"), 1)
        total_loss_pct = (10_000 - r.equity["equity"].iloc[-1]) / 10_000 * 100
        self.assertLess(total_loss_pct, 2.0)

    def test_the_lock_resets_on_the_next_day(self):
        df = bar(bar(flat(600), 122, low=3995.0), 127, low=3995.0)
        r = run({120: sig(sid="a"), 125: sig(sid="b"), 130: sig(sid="c"), 300: sig(sid="d")}, df)
        self.assertEqual(len(r.trades), 3)     # a and b lose, c is refused, d is on a later day

    def test_trades_per_day_cap(self):
        r = run({120: sig(sid="a"), 125: sig(sid="b")}, flat(), max_trades_per_day=1)
        self.assertEqual(len(r.trades), 1)

    def test_minimum_lot_above_the_risk_is_rejected(self):
        r = run({120: sig()}, flat(), initial_equity=100.0)
        self.assertEqual(len(r.trades), 0)
        self.assertEqual(r.rejections.get("plan_min_lot_exceeds_risk"), 1)

    def test_reward_below_one_to_two_after_costs_is_rejected(self):
        r = run({120: sig(tp=4006.0)}, flat())
        self.assertEqual(r.rejections.get("plan_reward_risk_below_min"), 1)

    def test_every_refused_setup_is_logged_with_the_reason_and_saved(self):
        r = run({120: sig(tp=4006.0), 140: sig(tp=4007.0, sid="t2")}, flat())
        self.assertEqual(len(r.rejection_log), 2)
        first = r.rejection_log[0]
        self.assertEqual((first["code"], first["side"], first["setup_id"]), ("reward_risk_below_min", "buy", "t1"))
        self.assertIn("after costs is below the minimum 2.00", first["reason"])
        self.assertEqual(first["time"], str(START + 121 * STEP))                 # decided at the close of bar 120
        db = Database(":memory:")
        save_result(db, r)
        saved = db.backtest_run(r.run_id)["summary"]["rejection_examples"]
        self.assertEqual([x["setup_id"] for x in saved], ["t1", "t2"])

    def test_a_gap_beyond_the_levels_cancels_the_trade(self):
        r = run({120: sig()}, bar(flat(), 121, open=3990.0, high=3991, low=3989, close=3990.0))
        self.assertEqual((len(r.trades), r.rejections.get("gap_beyond_levels")), (0, 1))

    def test_session_window_is_respected(self):
        r = run({120: sig()}, flat(), session=(7, 20))    # bar 120 is 06:00, the fill bar is 06:15: outside
        self.assertEqual(len(r.trades), 0)


class NoLookAhead(unittest.TestCase):
    def test_strategy_only_sees_bars_closed_by_the_decision_time(self):
        m15 = flat(600)
        h1, h4 = resample(m15, "1h"), resample(m15, "4h")
        s = Scripted({}, extra=("H1", "H4"))
        Backtester(s, {"M15": m15, "H1": h1, "H4": h4}, GOLD, BacktestConfig(entry_tf="M15", warmup_bars=100, lookback_bars=200)).run()
        self.assertGreater(len(s.checks), 400)
        self.assertTrue(all(s.checks))

    def test_changing_the_future_never_changes_earlier_decisions(self):
        class CloseRule(Scripted):
            def evaluate(self, data, seen=frozenset()):
                last = data["M15"].iloc[-1]
                if last.close > 4000.5:
                    return Evaluation("B", "signal", [StrategySignal("B", "buy", last.close, last.close - 4, last.close + 12,
                                                                     f"c-{last.time}", "M15", {})], [], experimental=True)
                return Evaluation("B", "no_setup", [], [], experimental=True)

        a = bar(flat(400), 200, close=4001.0, high=4001.2)
        b = a.copy()
        b.loc[230:, ["open", "high", "low", "close"]] = 3900.0         # a completely different future
        cfg = BacktestConfig(entry_tf="M15", warmup_bars=100, lookback_bars=200, max_hold_bars=10)
        ra = Backtester(CloseRule({}), {"M15": a}, GOLD, cfg).run()
        rb = Backtester(CloseRule({}), {"M15": b}, GOLD, cfg).run()
        self.assertEqual(ra.trades.iloc[0].entry_time, rb.trades.iloc[0].entry_time)
        self.assertEqual(ra.trades.iloc[0].entry, rb.trades.iloc[0].entry)
        self.assertEqual(ra.trades.iloc[0].setup_id, rb.trades.iloc[0].setup_id)


class Reproducibility(unittest.TestCase):
    def test_same_inputs_give_the_same_run_and_changed_inputs_a_different_one(self):
        df = bar(flat(), 122, high=4013.0)
        a, b = run({120: sig()}, df), run({120: sig()}, df)
        self.assertEqual(a.run_id, b.run_id)
        pd.testing.assert_frame_equal(a.trades, b.trades)
        self.assertNotEqual(a.run_id, run({120: sig()}, df, slippage=0.10).run_id)
        self.assertNotEqual(a.run_id, run({120: sig()}, bar(flat(), 122, high=4014.0)).run_id)
        self.assertNotEqual(a.fingerprint, run({120: sig()}, bar(flat(), 122, high=4014.0)).fingerprint)

    def test_results_are_saved_and_loaded_with_the_experimental_label(self):
        db = Database(":memory:")
        r = run({120: sig()}, bar(flat(), 122, high=4013.0))
        save_result(db, r, "unit test")
        saved = db.backtest_run(r.run_id)
        self.assertEqual(saved["summary"]["trades"], 1)
        self.assertTrue(saved["notes"].startswith("EXPERIMENTAL (Version B)"))
        self.assertEqual(len(db.backtest_trades(r.run_id)), 1)
        self.assertEqual(len(db.backtest_equity(r.run_id)), 2)


class BlockedVersionA(unittest.TestCase):
    def test_version_a_reports_blocked_and_produces_no_numbers(self):
        db = Database(":memory:")
        df = flat()
        r = Backtester(VersionAStrategy(), {"H1": resample(df, "1h"), "H4": resample(df, "4h"), "M15": df}, GOLD,
                       BacktestConfig.for_version("A", entry_tf="M15")).run()
        self.assertEqual((r.status, len(r.trades), r.metrics["trades"]), ("blocked", 0, 0))
        self.assertIn("disabled", " ".join(r.notes))
        self.assertTrue(r.equity.empty)
        save_result(db, r)
        self.assertEqual(db.backtest_run(r.run_id)["status"], "blocked")


class Validation(unittest.TestCase):
    def setUp(self):
        self.df = flat(900)
        for i in (150, 350, 550, 750):
            bar(self.df, i + 2, high=4013.0)
        self.script = {i: sig(sid=f"s{i}") for i in (150, 350, 550, 750)}
        self.cfg = BacktestConfig(entry_tf="M15", warmup_bars=100, lookback_bars=200)

    def test_in_and_out_of_sample_do_not_overlap_and_add_up(self):
        full = Backtester(Scripted(self.script), {"M15": self.df}, GOLD, self.cfg).run()
        res = in_out_of_sample(Scripted(self.script), {"M15": self.df}, GOLD, self.cfg, oos_fraction=0.4)
        ins, oos = res["in_sample"], res["out_of_sample"]
        self.assertEqual(len(ins.trades) + len(oos.trades), len(full.trades))
        self.assertTrue((ins.trades.entry_time < res["split_time"]).all())
        self.assertTrue((oos.trades.entry_time > res["split_time"]).all())

    def test_a_chosen_period_limits_both_windows(self):
        start, end = str(START + 300 * STEP), str(START + 700 * STEP)
        cfg = BacktestConfig(entry_tf="M15", warmup_bars=100, lookback_bars=200, start=start, end=end)
        res = in_out_of_sample(Scripted(self.script), {"M15": self.df}, GOLD, cfg, oos_fraction=0.5)
        trades = pd.concat([res["in_sample"].trades, res["out_of_sample"].trades])
        self.assertTrue((trades.entry_time >= pd.Timestamp(start)).all())
        self.assertTrue((trades.entry_time <= pd.Timestamp(end)).all())
        self.assertEqual(len(trades), 2)                 # the signals at bars 350 and 550 only
        self.assertGreater(res["split_time"], pd.Timestamp(start))
        self.assertLess(res["split_time"], pd.Timestamp(end))

    def test_walk_forward_windows_are_ordered_and_tests_follow_training(self):
        res = walk_forward(Scripted(self.script), {"M15": self.df}, GOLD, self.cfg, n_windows=2, train_fraction=0.5)
        w = res["windows"]
        self.assertEqual(len(w), 2)
        for x in w:
            self.assertEqual(x["test_start"], x["train_end"])
            self.assertLess(x["train_start"], x["train_end"])
        self.assertLess(w[0]["test_end"], w[1]["test_end"])
        self.assertEqual(res["oos_trade_count"], sum(len(x["test"].trades) for x in w))
        self.assertIn("No parameter", res["note"])


class Metrics(unittest.TestCase):
    def trades(self, pnls, rs=None):
        n = len(pnls)
        return pd.DataFrame({"pnl": pnls, "r": rs or [p / 100 for p in pnls], "planned_rr": 2.5, "session": "London (07-13)",
                             "vol_regime": "mid", "trend_regime": "trending"})

    def test_numbers(self):
        t = self.trades([200.0, -100.0, 200.0, -100.0])
        eq = pd.DataFrame({"equity": [10_000, 10_200, 10_100, 10_300, 10_200]})
        m = compute_metrics(t, eq, 10_000, trading_days=2)
        self.assertEqual((m["trades"], m["wins"], m["losses"], m["win_rate_pct"], m["profit_factor"]), (4, 2, 2, 50.0, 2.0))
        self.assertEqual((m["net_pnl"], m["avg_trades_per_day"], m["expectancy_money"], m["avg_reward_risk"]), (200.0, 2.0, 50.0, 2.5))
        self.assertAlmostEqual(m["max_drawdown_pct"], round(100 / 10_200 * 100, 2))
        self.assertEqual(m["by_session"]["London (07-13)"]["trades"], 4)
        self.assertIn("Only 4 trades", m["reliability"])

    def test_no_trades_means_no_numbers(self):
        m = compute_metrics(pd.DataFrame(), pd.DataFrame(), 10_000, 5)
        self.assertEqual((m["trades"], m["win_rate_pct"], m["profit_factor"], m["expectancy_r"]), (0, None, None, None))
        self.assertIn("Nothing can be concluded", m["reliability"])

    def test_profit_factor_is_undefined_without_losses(self):
        m = compute_metrics(self.trades([10.0, 20.0]), pd.DataFrame({"equity": [10_000, 10_010, 10_030]}), 10_000, 1)
        self.assertIsNone(m["profit_factor"])

    def test_reliability_and_sessions(self):
        self.assertIn("not statistically reliable", reliability_note(8))
        self.assertIn("reasonable sample", reliability_note(250))
        self.assertEqual(session_of(pd.Timestamp("2026-01-05 03:00")), "Asia (00-07)")
        self.assertEqual(session_of(pd.Timestamp("2026-01-05 15:00")), "New York (13-20)")
        self.assertEqual(session_of(pd.Timestamp("2026-01-05 22:00")), "Late (20-24)")


if __name__ == "__main__":
    unittest.main()
