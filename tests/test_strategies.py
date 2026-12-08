import dataclasses
import unittest

import config as legacy_config
from tests import scenario as selftest

from sdqm.strategies import (VERSION_B_DIFFERENCES, VERSION_B_PARAMS, StrategySignal, VERSION_A_ORDER, VersionAStrategy,
                             VersionBStrategy)
from sdqm.versions import VERSION_A_COMPONENTS


def confirm_all():
    return {f"U{n}": {"answer": "test", "confirmed_by": "tester"} for n in range(1, 16)}


class Stub:
    """Test-only stand-in for a confirmed rule. It exists to prove the plumbing, not to represent any strategy rule."""

    def __init__(self, key, stop=False, emit=False):
        self.key, self.stop, self.emit = key, stop, emit

    def run(self, ctx):
        if self.stop:
            return None
        if self.emit:
            ctx = {**ctx, "signal": StrategySignal("A", "buy", 4000.0, 3996.0, 4012.0, "stub-1", "H1", {})}
        return ctx


def stubs(**over):
    reg = {k: Stub(k) for k in VERSION_A_COMPONENTS}
    reg["take_profit"] = Stub("take_profit", emit=True)
    reg.update(over)
    return reg


H1 = selftest.to_df(selftest.build_sell_scenario())
TEST_PARAMS = dict(zone_tfs=["H1"], entry_tf="H1", divergence_tfs=["H1"], require_divergence=False, swing_lookback=3,
                   qm_touch_tolerance_atr=0.3, solid_body_ratio=0.7, zone_min_candles=4, fib_min=0.5, qm_zone_overshoot_atr=2.0,
                   max_bars_after_break=40, zone_max_age_bars=120)


class VersionATests(unittest.TestCase):
    def test_blocked_by_default_and_never_signals(self):
        ev = VersionAStrategy().evaluate({"H1": H1, "H4": H1})
        self.assertEqual((ev.status, ev.signals), ("blocked", []))
        self.assertIn("domain_break", ev.unresolved)
        self.assertIn("U10", ev.unresolved["domain_break"])

    def test_blocked_even_with_a_perfect_looking_chart(self):
        # the same chart that gives a Version B signal must give Version A nothing
        self.assertEqual(VersionAStrategy().evaluate({"H1": H1}).signals, [])

    def test_confirmed_but_not_implemented_is_still_blocked(self):
        ev = VersionAStrategy(confirmations=confirm_all()).evaluate({})
        self.assertEqual(ev.status, "blocked")
        self.assertTrue(all("no implementation registered" in v for v in ev.unresolved.values()))

    def test_implemented_but_not_confirmed_is_still_blocked(self):
        ev = VersionAStrategy(confirmations={}, registry=stubs()).evaluate({})
        self.assertEqual(ev.status, "blocked")

    def test_one_missing_confirmation_blocks_everything(self):
        conf = confirm_all()
        del conf["U10"]
        ev = VersionAStrategy(confirmations=conf, registry=stubs()).evaluate({})
        self.assertEqual(ev.status, "blocked")
        self.assertEqual(list(ev.unresolved), ["domain_break"])

    def test_pipeline_runs_in_document_order_only_when_everything_is_in_place(self):
        calls = []

        class Rec(Stub):
            def run(self, ctx):
                calls.append(self.key)
                return super().run(ctx)

        reg = {k: Rec(k, emit=(k == "take_profit")) for k in VERSION_A_COMPONENTS}
        ev = VersionAStrategy(confirmations=confirm_all(), registry=reg).evaluate({})
        self.assertEqual(ev.status, "signal")
        self.assertEqual(calls, list(VERSION_A_ORDER))
        self.assertEqual(ev.signals[0].version, "A")

    def test_a_step_can_stop_the_pipeline(self):
        ev = VersionAStrategy(confirmations=confirm_all(), registry=stubs(quasimodo=Stub("quasimodo", stop=True))).evaluate({})
        self.assertEqual(ev.status, "no_setup")

    def test_already_traded_setup_is_not_repeated(self):
        ev = VersionAStrategy(confirmations=confirm_all(), registry=stubs()).evaluate({}, seen=frozenset({"stub-1"}))
        self.assertEqual(ev.status, "no_setup")

    def test_describe_lists_every_disabled_component_for_the_dashboard(self):
        d = VersionAStrategy().describe()
        self.assertFalse(d["runnable"])
        self.assertEqual(set(d["components"]), set(VERSION_A_COMPONENTS))
        self.assertEqual(len(d["open_items"]), 15)
        self.assertTrue(all(c["status"] == "disabled" for c in d["components"].values()))


class VersionBTests(unittest.TestCase):
    def test_sell_signal_on_the_synthetic_setup_and_it_is_labelled_experimental(self):
        b = VersionBStrategy(overrides=TEST_PARAMS)
        ev = b.evaluate({"H1": H1})
        self.assertTrue(b.experimental and ev.experimental)
        self.assertEqual(ev.status, "signal")
        s = ev.signals[0]
        self.assertEqual((s.version, s.side), ("B", "sell"))
        self.assertTrue(s.sl > s.entry_hint > s.tp)
        self.assertTrue(s.info["experimental"])

    def test_buy_mirror(self):
        m = H1.copy()
        m["open"], m["close"], m["high"], m["low"] = 4000 - H1["open"], 4000 - H1["close"], 4000 - H1["low"], 4000 - H1["high"]
        ev = VersionBStrategy(overrides=TEST_PARAMS).evaluate({"H1": m})
        self.assertEqual(ev.signals[0].side, "buy")

    def test_seen_setups_are_not_repeated(self):
        b = VersionBStrategy(overrides=TEST_PARAMS)
        sid = b.evaluate({"H1": H1}).signals[0].setup_id
        self.assertEqual(b.evaluate({"H1": H1}, seen=frozenset({sid})).signals, [])

    def test_missing_data_is_reported_not_guessed(self):
        ev = VersionBStrategy().evaluate({"H1": H1})
        self.assertEqual(ev.status, "blocked")
        self.assertIn("M15", ev.notes[0])

    def test_parameters_are_fixed_here_and_not_taken_from_config_py(self):
        original = legacy_config.Config.zone_min_candles
        try:
            legacy_config.Config.zone_min_candles = 99          # someone edits the old config
            b = VersionBStrategy()
            self.assertEqual(b.config.zone_min_candles, VERSION_B_PARAMS["zone_min_candles"])
            self.assertEqual(b.config.solid_body_ratio, 0.5)
        finally:
            legacy_config.Config.zone_min_candles = original

    def test_differences_from_version_a_are_documented(self):
        self.assertGreaterEqual(len(VERSION_B_DIFFERENCES), 10)
        d = VersionBStrategy().describe()
        self.assertEqual(len(d["differences_from_A"]), len(VERSION_B_DIFFERENCES))
        self.assertTrue(d["experimental"])


class SeparationTests(unittest.TestCase):
    def test_the_two_versions_share_no_parameters(self):
        a, b = VersionAStrategy(), VersionBStrategy()
        self.assertFalse(hasattr(a, "config") or hasattr(a, "params"))
        self.assertEqual((a.version, b.version, a.experimental, b.experimental), ("A", "B", False, True))


if __name__ == "__main__":
    unittest.main()
