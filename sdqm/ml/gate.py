"""
Machine-learning scaffolding. Deliberately inert today.

 * A model can only be TRAINED with enough labelled setups (MIN_TRAINING_SAMPLES). With less, training refuses.
 * A model can only ADVISE (a quality score and an optional veto) on a signal that already passed every confirmed strategy rule.
 * It can never create a signal, change a stop or target, or authorise a trade. can_authorize_trades is False by construction.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import pandas as pd

from ..strategies.base import StrategySignal

MIN_TRAINING_SAMPLES = 500


class InsufficientDataError(RuntimeError):
    pass


class MissingDependencyError(RuntimeError):
    pass


@dataclass(frozen=True)
class MLAdvice:
    score: Optional[float]
    veto: bool
    reason: str


def labeled_setup_count(db) -> int:
    """Labelled outcomes available today (backtest trades with a result). Real trades would be added here later."""
    return int(db.count("backtest_trades", "r IS NOT NULL"))


class SetupQualityModel:
    can_authorize_trades = False   # constant on purpose

    def __init__(self, kind: str = "random_forest", veto_below: float = 0.0):
        if kind not in ("random_forest", "xgboost", "lightgbm"):
            raise ValueError("kind must be random_forest, xgboost or lightgbm")
        self.kind, self.veto_below, self.model, self.columns = kind, veto_below, None, None

    def _make(self):
        try:
            if self.kind == "random_forest":
                from sklearn.ensemble import RandomForestClassifier
                return RandomForestClassifier(n_estimators=200, min_samples_leaf=5, random_state=0)
            if self.kind == "xgboost":
                from xgboost import XGBClassifier
                return XGBClassifier(n_estimators=200, max_depth=3, learning_rate=0.05, random_state=0)
            from lightgbm import LGBMClassifier
            return LGBMClassifier(n_estimators=200, num_leaves=8, learning_rate=0.05, random_state=0, verbose=-1)
        except ImportError as exc:
            raise MissingDependencyError(f"{self.kind} needs its package installed (see requirements-ml.txt)") from exc

    def train(self, X: pd.DataFrame, y: pd.Series) -> None:
        if len(y) < MIN_TRAINING_SAMPLES:
            raise InsufficientDataError(f"{len(y)} labelled setups is not enough. At least {MIN_TRAINING_SAMPLES} are required.")
        if y.nunique() < 2:
            raise InsufficientDataError("the labels contain only one outcome")
        model = self._make()
        model.fit(X.fillna(-1), y)
        self.model, self.columns = model, list(X.columns)

    def advise(self, features: Dict[str, Optional[float]]) -> MLAdvice:
        if self.model is None:
            return MLAdvice(None, False, "no trained model: no advice")
        row = pd.DataFrame([{c: (-1 if features.get(c) is None else features[c]) for c in self.columns}])
        p = float(self.model.predict_proba(row)[0][1])
        return MLAdvice(p, p < self.veto_below, f"estimated probability of a good outcome {p:.2f}")


class MLGate:
    """Sits AFTER the strategy. It can pass a signal through unchanged or veto it. Nothing else."""

    def __init__(self, model: Optional[SetupQualityModel] = None):
        self.model = model

    def apply(self, signal: Optional[StrategySignal], features: Dict[str, Optional[float]]) -> Tuple[Optional[StrategySignal], MLAdvice]:
        if signal is None:
            return None, MLAdvice(None, False, "no signal: the model cannot create one")
        if self.model is None:
            return signal, MLAdvice(None, False, "ML is off")
        advice = self.model.advise(features)
        return (None if advice.veto else signal), advice
