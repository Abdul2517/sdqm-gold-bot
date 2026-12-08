"""
Position sizing from the broker's real symbol specification, with costs inside the risk.

Entry is the real fill side: ask for a buy, bid for a sell. A buy stop is triggered by the bid and a sell stop by the
ask, so the spread is already inside the entry-to-stop distance. Slippage (adverse, on entry and stop) and commission
are added on top. Reward is after commission. The trade is rejected, never forced, if it cannot meet the rules.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SymbolSpec:
    tick_size: float
    tick_value_profit: float   # account currency per tick per 1.0 lot, for a winning trade
    tick_value_loss: float     # account currency per tick per 1.0 lot, for a losing trade
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    digits: int = 3
    point: float = 0.001
    stops_level_points: int = 0

    def __post_init__(self):
        for name in ("tick_size", "tick_value_profit", "tick_value_loss", "volume_min", "volume_step", "volume_max"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

    def loss_per_price_unit_per_lot(self) -> float:
        return self.tick_value_loss / self.tick_size

    def profit_per_price_unit_per_lot(self) -> float:
        return self.tick_value_profit / self.tick_size


@dataclass(frozen=True)
class CostModel:
    slippage: float = 0.0            # adverse price units on entry and on a stop fill
    commission_per_lot: float = 0.0  # round-turn, account currency per 1.0 lot


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float

    @property
    def spread(self) -> float:
        return self.ask - self.bid


@dataclass(frozen=True)
class TradePlan:
    side: str
    entry: float
    sl: float
    tp: float
    lots: float
    risk_money: float
    reward_money: float
    reward_risk: float
    loss_per_lot: float
    reward_per_lot: float
    spread: float


@dataclass(frozen=True)
class PlanResult:
    ok: bool
    code: str
    reason: str = ""
    plan: Optional[TradePlan] = None


def _decimals(step: float) -> int:
    return max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0


def plan_trade(side: str, quote: Quote, sl: float, tp: float, equity: float, spec: SymbolSpec,
               risk_pct: float, min_reward_risk: float, costs: CostModel = CostModel()) -> PlanResult:
    if side not in ("buy", "sell"):
        return PlanResult(False, "bad_side", "side must be 'buy' or 'sell'")
    if equity <= 0:
        return PlanResult(False, "invalid_equity", "equity must be positive")
    if sl is None or tp is None or sl <= 0 or tp <= 0:
        return PlanResult(False, "missing_sl_tp", "a trade needs both a stop-loss and a take-profit")

    entry = quote.ask if side == "buy" else quote.bid
    levels_ok = (sl < entry < tp) if side == "buy" else (tp < entry < sl)
    if not levels_ok:
        return PlanResult(False, "invalid_levels", f"{side}: stop-loss and take-profit are on the wrong side of the entry {entry}")

    sl_dist, tp_dist = abs(entry - sl), abs(tp - entry)
    loss_per_lot = (sl_dist + costs.slippage) * spec.loss_per_price_unit_per_lot() + costs.commission_per_lot
    reward_per_lot = tp_dist * spec.profit_per_price_unit_per_lot() - costs.commission_per_lot
    if reward_per_lot <= 0:
        return PlanResult(False, "no_reward", "reward is not positive after commission")

    rr = reward_per_lot / loss_per_lot
    if rr + 1e-12 < min_reward_risk:
        return PlanResult(False, "reward_risk_below_min",
                          f"reward/risk {rr:.2f} after costs is below the minimum {min_reward_risk:.2f}")

    risk_cap = equity * risk_pct / 100.0
    step = spec.volume_step
    lots = math.floor(risk_cap / loss_per_lot / step + 1e-9) * step
    max_lots = math.floor(spec.volume_max / step + 1e-9) * step
    lots = min(lots, max_lots)
    if lots * loss_per_lot > risk_cap + 1e-9:  # floating point safety: step down once
        lots -= step
    lots = round(lots, _decimals(step) + 2)
    if lots < spec.volume_min - 1e-12:
        min_risk = spec.volume_min * loss_per_lot
        return PlanResult(False, "min_lot_exceeds_risk",
                          f"the smallest lot {spec.volume_min} would risk {min_risk:.2f} "
                          f"({min_risk / equity * 100:.2f}% of equity), above the {risk_pct}% limit ({risk_cap:.2f})")

    plan = TradePlan(side, entry, sl, tp, lots, lots * loss_per_lot, lots * reward_per_lot, rr,
                     loss_per_lot, reward_per_lot, quote.spread)
    return PlanResult(True, "ok", "", plan)
