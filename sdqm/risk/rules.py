"""Pre-trade rule checks. These are independent of any strategy version."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from .sizing import PlanResult


@dataclass(frozen=True)
class Violation:
    code: str
    message: str


def pre_trade_violations(*, plan_result: PlanResult, open_positions: int, guard_allows: Tuple[bool, str],
                         emergency_active: bool, demo_ok: bool, version_allowed: bool,
                         max_open_positions: int = 1, equity: Optional[float] = None,
                         risk_pct: Optional[float] = None) -> List[Violation]:
    out: List[Violation] = []
    if emergency_active:
        out.append(Violation("emergency_stop", "the emergency stop is active"))
    if not demo_ok:
        out.append(Violation("not_demo", "the account is not a demo account"))
    if not version_allowed:
        out.append(Violation("version_not_allowed", "this strategy version is not approved for demo execution or has unresolved rules"))
    if open_positions >= max_open_positions:
        out.append(Violation("position_limit", "a position is already open"))
    if not guard_allows[0]:
        out.append(Violation("daily_limit", guard_allows[1] or "daily loss limit"))
    if not plan_result.ok:
        out.append(Violation(f"plan_{plan_result.code}", plan_result.reason))
    elif equity is not None and risk_pct is not None:
        cap = equity * risk_pct / 100.0
        if plan_result.plan.risk_money > cap + 1e-9:
            out.append(Violation("risk_cap_exceeded", f"planned risk {plan_result.plan.risk_money:.2f} is above {cap:.2f}"))
    return out


def check_sl_modification(side: str, old_sl: float, new_sl: Optional[float]) -> Optional[Violation]:
    """A stop may be tightened but never removed or widened."""
    if new_sl is None or new_sl <= 0:
        return Violation("sl_removed", "the stop-loss cannot be removed")
    if side == "buy" and new_sl < old_sl - 1e-12:
        return Violation("sl_widened", "the stop-loss cannot be moved further from the entry")
    if side == "sell" and new_sl > old_sl + 1e-12:
        return Violation("sl_widened", "the stop-loss cannot be moved further from the entry")
    return None


def check_no_size_escalation(prev_trade_lost: bool, prev_risk_money: float, new_risk_money: float) -> Optional[Violation]:
    """No martingale: after a loss the next trade may not risk more money than the one that lost."""
    if prev_trade_lost and new_risk_money > prev_risk_money * (1 + 1e-9):
        return Violation("size_escalation", "risk cannot be increased after a losing trade")
    return None
