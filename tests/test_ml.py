import unittest

import numpy as np
import pandas as pd

from sdqm.db import Database
from sdqm.ml import (MIN_TRAINING_SAMPLES, InsufficientDataError, MLAdvice, MLGate, SetupQualityModel, labeled_setup_count,
                     setup_features)
from sdqm.strategies.base import StrategySignal
from tests.helpers import make_candles

SIG = StrategySignal("B", "buy", 4000.0, 3996.0, 4012.0, "x", "H1", {})


class MLTests(unittest.TestCase):
    def test_training_refuses_with_too_little_data(self):
        m = SetupQualityModel()
        with self.assertRaises(InsufficientDataError):
            m.train(pd.DataFrame({"a": range(8)}), pd.Series([0, 1] * 4))
        self.assertIsNone(m.model)

    def test_training_refuses_a_single_outcome(self):
        with self.assertRaises(InsufficientDataError):
            SetupQualityModel().train(pd.DataFrame({"a": range(MIN_TRAINING_SAMPLES)}), pd.Series([1] * MIN_TRAINING_SAMPLES))

    def test_no_model_means_no_advice_and_the_signal_is_untouched(self):
        sig, adv = MLGate(None).apply(SIG, {})
        self.assertIs(sig, SIG)
        self.assertEqual(adv.reason, "ML is off")
        sig, adv = MLGate(SetupQualityModel()).apply(SIG, {})
        self.assertIs(sig, SIG)
        self.assertIsNone(adv.score)

    def test_the_gate_cannot_create_a_signal(self):
        sig, adv = MLGate(SetupQualityModel()).apply(None, {})
        self.assertIsNone(sig)
        self.assertFalse(SetupQualityModel.can_authorize_trades)
        self.assertFalse(hasattr(MLGate, "authorize"))

    def test_a_veto_removes_a_signal_but_never_edits_it(self):
        class Veto(SetupQualityModel):
            def advise(self, features):
                return MLAdvice(0.1, True, "low")

        sig, adv = MLGate(Veto()).apply(SIG, {})
        self.assertIsNone(sig)
        self.assertTrue(adv.veto)

    def test_features_depend_only_on_the_data_handed_in(self):
        base = make_candles(400)
        f1 = setup_features({"M15": base.iloc[:300]}, SIG)
        self.assertEqual(f1, setup_features({"M15": base.iloc[:300].copy()}, SIG))        # deterministic
        self.assertNotEqual(f1["atr"], setup_features({"M15": base.iloc[:301]}, SIG)["atr"])  # one more bar changes it
        self.assertEqual(set(f1), {"side_buy", "hour", "atr", "atr_percentile", "efficiency_ratio", "planned_rr", "stop_atr", "spread_price"})
        self.assertAlmostEqual(f1["planned_rr"], 3.0)

    def test_labelled_count_starts_at_zero(self):
        self.assertEqual(labeled_setup_count(Database(":memory:")), 0)

    @unittest.skipUnless(__import__("importlib").util.find_spec("sklearn"), "scikit-learn not installed")
    def test_training_works_with_enough_data_and_only_advises(self):
        rng = np.random.default_rng(0)
        X = pd.DataFrame({"a": rng.normal(size=600), "b": rng.normal(size=600)})
        y = pd.Series((X["a"] > 0).astype(int))
        m = SetupQualityModel(veto_below=0.5)
        m.train(X, y)
        good = m.advise({"a": 2.0, "b": 0.0})
        bad = m.advise({"a": -2.0, "b": 0.0})
        self.assertGreater(good.score, bad.score)
        self.assertFalse(good.veto)
        self.assertTrue(bad.veto)


if __name__ == "__main__":
    unittest.main()
