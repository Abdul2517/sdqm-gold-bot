"""Execution safety: emergency stop, demo guard, duplicate guard, order validation, post-fill verification, reconnection."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, List, Optional

from ..risk.sizing import Quote, SymbolSpec

MT5_ACCOUNT_TRADE_MODE_DEMO = 0  # MetaTrader5.ACCOUNT_TRADE_MODE_DEMO (contest = 1, real = 2)


class LiveAccountError(RuntimeError):
    pass


class DemoGuard:
    @staticmethod
    def assert_demo(account_trade_mode: Optional[int]) -> None:
        """Only a plain demo account passes. Contest, real and unknown modes are refused."""
        if account_trade_mode != MT5_ACCOUNT_TRADE_MODE_DEMO:
            raise LiveAccountError(f"Refusing to trade: account trade mode {account_trade_mode!r} is not a demo account")


class EmergencyStop:
    """Create the file (or call trigger) and every new order is blocked. Only clear() releases it."""

    def __init__(self, path: str = "EMERGENCY_STOP"):
        self.path = path
        self._memory_reason: Optional[str] = None

    def trigger(self, reason: str = "manual") -> None:
        self._memory_reason = reason
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(f"{datetime.now(timezone.utc).isoformat()} {reason}\n")

    def active(self) -> bool:
        return self._memory_reason is not None or os.path.exists(self.path)

    def reason(self) -> str:
        if self._memory_reason:
            return self._memory_reason
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                return f.read().strip() or "file present"
        return ""

    def clear(self) -> None:
        self._memory_reason = None
        if os.path.exists(self.path):
            os.remove(self.path)


class DuplicateGuard:
    """One order per setup id, plus a minimum gap between any two orders. Persisted so a restart cannot repeat an order.
    Call claim() BEFORE sending. Call release() only if the broker definitively rejected the order.
    If the reply is unclear (timeout), keep the claim and reconcile with the open positions."""

    def __init__(self, state_path: Optional[str] = None, min_seconds_between_orders: float = 30.0,
                 clock: Callable[[], float] = time.time):
        self.state_path = state_path
        self.min_gap = min_seconds_between_orders
        self.clock = clock
        self.claimed: List[str] = []
        self.last_order_time: Optional[float] = None
        if state_path and os.path.exists(state_path):
            try:
                with open(state_path, encoding="utf-8") as f:
                    data = json.load(f)
                self.claimed = list(data.get("claimed", []))
                self.last_order_time = data.get("last_order_time")
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if not self.state_path:
            return
        folder = os.path.dirname(self.state_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"claimed": self.claimed[-500:], "last_order_time": self.last_order_time}, f)
        os.replace(tmp, self.state_path)

    def claim(self, setup_id: str) -> bool:
        now = self.clock()
        if setup_id in self.claimed:
            return False
        if self.last_order_time is not None and now - self.last_order_time < self.min_gap:
            return False
        self.claimed.append(setup_id)
        self.last_order_time = now
        self._save()
        return True

    def release(self, setup_id: str) -> None:
        if setup_id in self.claimed:
            self.claimed.remove(setup_id)
            self._save()


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: str
    volume: float
    price: float
    sl: Optional[float]
    tp: Optional[float]
    setup_id: str
    version: str
    magic: int = 0


def validate_order(req: OrderRequest, spec: SymbolSpec, quote: Quote, expected_symbol: str,
                   allowed_versions: Iterable[str] = (), max_price_deviation: float = 1.0) -> List[str]:
    """Returns a list of problems. An empty list means the order may be sent."""
    problems: List[str] = []
    if req.symbol != expected_symbol:
        problems.append(f"symbol {req.symbol!r} is not the expected {expected_symbol!r}")
    if req.version not in tuple(allowed_versions):
        problems.append(f"version {req.version!r} is not allowed to place orders")
    if req.side not in ("buy", "sell"):
        problems.append("side must be 'buy' or 'sell'")
        return problems
    if req.volume < spec.volume_min - 1e-12 or req.volume > spec.volume_max + 1e-12:
        problems.append(f"volume {req.volume} is outside {spec.volume_min} to {spec.volume_max}")
    steps = req.volume / spec.volume_step
    if abs(steps - round(steps)) > 1e-6:
        problems.append(f"volume {req.volume} is not a multiple of the lot step {spec.volume_step}")
    if req.sl is None or req.tp is None or req.sl <= 0 or req.tp <= 0:
        problems.append("stop-loss and take-profit are both required")
        return problems
    market = quote.ask if req.side == "buy" else quote.bid
    if abs(req.price - market) > max_price_deviation:
        problems.append(f"order price {req.price} is more than {max_price_deviation} away from the market {market}")
    ok_levels = (req.sl < market < req.tp) if req.side == "buy" else (req.tp < market < req.sl)
    if not ok_levels:
        problems.append("stop-loss and take-profit are on the wrong side of the market price")
    min_dist = spec.stops_level_points * spec.point
    if min_dist and (abs(market - req.sl) < min_dist or abs(market - req.tp) < min_dist):
        problems.append(f"stop-loss or take-profit is closer than the broker minimum distance {min_dist}")
    return problems


def verify_position_levels(requested_sl: float, requested_tp: float, position: Optional[dict],
                           tolerance: float = 1e-6) -> List[str]:
    """Run after a fill. position is a dict with 'sl' and 'tp' as read back from the broker (or None if not found)."""
    if position is None:
        return ["position not found after the fill"]
    issues: List[str] = []
    if not position.get("sl") or abs(position["sl"] - requested_sl) > tolerance:
        issues.append(f"stop-loss on the position is {position.get('sl')}, expected {requested_sl}")
    if not position.get("tp") or abs(position["tp"] - requested_tp) > tolerance:
        issues.append(f"take-profit on the position is {position.get('tp')}, expected {requested_tp}")
    return issues


class ConnectionMonitor:
    """Tries to restore the MT5 connection with growing waits. While it returns False, no orders may be sent."""

    def __init__(self, is_connected: Callable[[], bool], reconnect: Callable[[], bool], max_attempts: int = 5,
                 base_delay: float = 2.0, max_delay: float = 60.0, sleep: Callable[[float], None] = time.sleep,
                 on_event: Optional[Callable[[str, dict], None]] = None):
        self.is_connected, self.reconnect = is_connected, reconnect
        self.max_attempts, self.base_delay, self.max_delay = max_attempts, base_delay, max_delay
        self.sleep, self.on_event = sleep, on_event

    def _event(self, name: str, **fields) -> None:
        if self.on_event:
            self.on_event(name, fields)

    def ensure(self) -> bool:
        if self.is_connected():
            return True
        self._event("connection_lost")
        for attempt in range(self.max_attempts):
            self.sleep(min(self.max_delay, self.base_delay * (2 ** attempt)))
            try:
                restored = bool(self.reconnect()) and bool(self.is_connected())
            except Exception as exc:  # a failing reconnect must never crash the bot
                self._event("reconnect_error", attempt=attempt + 1, error=str(exc))
                restored = False
            if restored:
                self._event("connection_restored", attempts=attempt + 1)
                return True
            self._event("reconnect_failed", attempt=attempt + 1)
        self._event("connection_gave_up", attempts=self.max_attempts)
        return False
