"""
Version profiles. Version A is your original strategy and stays disabled until every rule it needs is confirmed by you.
Version B is the experimental research version and is always labelled as experimental.

Confirmations live in confirmations/version_a_confirmed.json, written only after you confirm a rule, for example:
  {"U10": {"answer": "<what Domain Break is>", "confirmed_by": "Abdul Wahab", "date": "2026-11-20"}}
Approvals for demo execution live in confirmations/approvals.json:  {"A": true}  or  {"B": true}
Nothing in the code writes either file.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Dict, List, Mapping, Tuple

OPEN_ITEMS: Dict[str, str] = {
    "U1": "What makes a candle solid (Z3)",
    "U2": "How support or resistance near a zone is judged (Z4, Z5)",
    "U3": "Zone edges, expiry and maximum age (Z8)",
    "U4": "What it means for the QM to break the zone (Q3)",
    "U5": "How swing highs and lows are chosen (Q4)",
    "U6": "Whether price must close beyond the QM level before the retrace (Q5)",
    "U7": "Which indicator is used for divergence (D3)",
    "U8": "How divergence is measured and which timeframes count (D2, D4)",
    "U9": "Fibonacci swing anchors, levels and entry method (E2)",
    "U10": "What Domain Break is (E3)",
    "U11": "Entry timeframe and confirmation candle (E4)",
    "U12": "Stop-loss placement (X1)",
    "U13": "Which edge of the opposing zone is the target (X2)",
    "U14": "Trade management after entry (X4)",
    "U15": "Trading sessions and conditions to avoid (F1)",
    "U16": "When the trading day resets (Master Plan section 4)",
}

# component key -> (description, open items that must be confirmed before it can run)
VERSION_A_COMPONENTS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "zones": ("Supply and demand zones on H1/H4", ("U1", "U2", "U3")),
    "quasimodo": ("Quasimodo detection", ("U4", "U5", "U6")),
    "divergence": ("Volume divergence", ("U7", "U8")),
    "retrace": ("Retrace to the marked QM point", ()),  # stated in the doc (E1); depends on the QM component
    "fibonacci_entry": ("Fibonacci scalping entry", ("U9",)),
    "domain_break": ("Domain Break in MT5", ("U10",)),
    "entry_timeframe": ("Entry timeframe and confirmation", ("U11",)),
    "stop_loss": ("Stop-loss placement", ("U12",)),
    "take_profit": ("Take-profit placement", ("U13",)),
    "trade_management": ("Trade management", ("U14",)),
    "sessions": ("Sessions and conditions to avoid", ("U15",)),
}


class UnresolvedRuleError(RuntimeError):
    """Raised when something tries to use Version A before its rules are confirmed."""


@dataclass(frozen=True)
class VersionProfile:
    code: str
    name: str
    experimental: bool
    components: Mapping[str, Tuple[str, Tuple[str, ...]]]

    def missing_items(self, confirmations: Mapping[str, dict]) -> List[str]:
        needed = sorted({i for _, (_, items) in self.components.items() for i in items}, key=lambda s: int(s[1:]))
        return [i for i in needed if not _is_confirmed(confirmations.get(i))]

    def disabled_components(self, confirmations: Mapping[str, dict]) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for key, (_, items) in self.components.items():
            missing = [i for i in items if not _is_confirmed(confirmations.get(i))]
            if missing:
                out[key] = missing
        return out

    def is_runnable(self, confirmations: Mapping[str, dict]) -> bool:
        return not self.disabled_components(confirmations)

    def require_runnable(self, confirmations: Mapping[str, dict]) -> None:
        disabled = self.disabled_components(confirmations)
        if disabled:
            detail = "; ".join(f"{k} needs {', '.join(v)}" for k, v in disabled.items())
            raise UnresolvedRuleError(f"Version {self.code} cannot run: unresolved rules ({detail})")


def _is_confirmed(entry) -> bool:
    return bool(entry) and bool(str(entry.get("answer", "")).strip()) and bool(str(entry.get("confirmed_by", "")).strip())


VERSION_A = VersionProfile("A", "Original strategy (Forex By Abdullah Explained)", False, VERSION_A_COMPONENTS)
VERSION_B = VersionProfile("B", "Experimental (loosened rules, research only)", True, {})
VERSION_B2 = VersionProfile("B2", "Experimental variant of B: 2.2R fallback target (research only)", True, {})
PROFILES: Dict[str, VersionProfile] = {"A": VERSION_A, "B": VERSION_B, "B2": VERSION_B2}


def load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def executable_versions(confirmations: Mapping[str, dict], approvals: Mapping[str, object]) -> Tuple[str, ...]:
    """Versions allowed to place demo orders: rules confirmed AND your explicit approval recorded. Default: none."""
    out = []
    for code, profile in PROFILES.items():
        if approvals.get(code) is True and profile.is_runnable(confirmations):
            out.append(code)
    return tuple(out)


def result_label(code: str) -> str:
    if code == "B":
        return "EXPERIMENTAL (Version B). Not the original strategy. Not actual trading performance."
    if code == "B2":
        return "EXPERIMENTAL (Version B2). Not the original strategy. Not actual trading performance."
    if code == "A":
        return "Version A (original strategy)"
    raise ValueError(f"unknown version {code!r}")
