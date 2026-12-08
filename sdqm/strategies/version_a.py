"""
Version A: your original strategy.

No trading rule is written here. Each step of your document is a COMPONENT that needs two things before it can run:
  1. every open item it depends on is confirmed by you (confirmations/version_a_confirmed.json), and
  2. an implementation of the confirmed rule is registered.
Until both are true for every step, evaluate() returns status "blocked" and never produces a signal.
The orchestration below only passes a context from one step to the next in the order of your document.
"""
from __future__ import annotations

from typing import Dict, FrozenSet, Mapping, Optional, Tuple

import pandas as pd

from ..versions import OPEN_ITEMS, VERSION_A, VERSION_A_COMPONENTS
from .base import Evaluation, StrategySignal

# Order of the steps in "Forex By Abdullah Explained", with the entry and exit parts the document leaves open placed after them.
VERSION_A_ORDER: Tuple[str, ...] = ("sessions", "zones", "quasimodo", "divergence", "retrace", "fibonacci_entry",
                                     "domain_break", "entry_timeframe", "stop_loss", "take_profit", "trade_management")


class VersionAStrategy:
    version = "A"
    experimental = False

    def __init__(self, confirmations: Optional[Mapping[str, dict]] = None, registry: Optional[Mapping[str, object]] = None):
        self.confirmations = dict(confirmations or {})
        self.registry = dict(registry or {})   # component key -> object with run(context) -> context | None

    def required_timeframes(self) -> Tuple[str, ...]:
        return ("H1", "H4")   # the document names H1/H4 for zones; the entry timeframe is still unresolved

    def blockers(self) -> Dict[str, list]:
        out: Dict[str, list] = dict(VERSION_A.disabled_components(self.confirmations))
        for key in VERSION_A_COMPONENTS:
            if key not in self.registry:
                out.setdefault(key, []).append("no implementation registered")
        return out

    def describe(self) -> dict:
        blockers = self.blockers()
        return {"version": "A", "name": VERSION_A.name, "runnable": not blockers,
                "components": {k: {"description": d, "open_items": list(items),
                                   "status": "disabled" if k in blockers else "enabled",
                                   "blocked_by": blockers.get(k, [])} for k, (d, items) in VERSION_A_COMPONENTS.items()},
                "open_items": {i: OPEN_ITEMS[i] for i in VERSION_A.missing_items(self.confirmations)}}

    def evaluate(self, data: Dict[str, pd.DataFrame], seen: FrozenSet[str] = frozenset()) -> Evaluation:
        blockers = self.blockers()
        if blockers:
            detail = "; ".join(f"{k}: {', '.join(v)}" for k, v in blockers.items())
            return Evaluation("A", "blocked", [], [f"Version A is disabled until its rules are confirmed ({detail})"], blockers)
        context: Dict[str, object] = {"data": data, "seen": seen}
        for key in VERSION_A_ORDER:
            result = self.registry[key].run(context)
            if result is None:
                return Evaluation("A", "no_setup", [], [f"stopped at step '{key}'"])
            context = result
        sig = context.get("signal")
        if not isinstance(sig, StrategySignal) or sig.version != "A":
            return Evaluation("A", "no_setup", [], ["the final step did not produce a Version A signal"])
        if sig.setup_id in seen:
            return Evaluation("A", "no_setup", [], ["setup already traded"])
        return Evaluation("A", "signal", [sig], [])
