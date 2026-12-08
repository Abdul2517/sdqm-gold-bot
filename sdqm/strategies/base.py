from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Protocol, Tuple

import pandas as pd


@dataclass(frozen=True)
class StrategySignal:
    version: str
    side: str
    entry_hint: float      # price seen at decision time; the real fill price comes from the broker
    sl: float
    tp: float
    setup_id: str
    timeframe: str
    info: dict = field(default_factory=dict, compare=False, hash=False)


@dataclass
class Evaluation:
    version: str
    status: str                                   # "blocked" | "no_setup" | "signal"
    signals: List[StrategySignal] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    unresolved: Dict[str, List[str]] = field(default_factory=dict)   # component -> open items still unconfirmed
    experimental: bool = False


class Strategy(Protocol):
    version: str
    experimental: bool

    def required_timeframes(self) -> Tuple[str, ...]: ...
    def evaluate(self, data: Dict[str, pd.DataFrame], seen: FrozenSet[str] = frozenset()) -> Evaluation: ...
    def describe(self) -> dict: ...
