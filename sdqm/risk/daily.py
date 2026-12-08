"""Daily loss lock. The limit is measured on equity (so open exposure counts) against the equity at the start of the day."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple


class DailyLossGuard:
    def __init__(self, max_loss_pct: float, state_path: Optional[str] = None, reset_hour: int = 0,
                 on_lock: Optional[Callable[[dict], None]] = None):
        if max_loss_pct <= 0:
            raise ValueError("max_loss_pct must be positive")
        self.max_loss_pct = max_loss_pct
        self.state_path = state_path
        self.reset_hour = reset_hour
        self.on_lock = on_lock
        self.state: Dict = {"day": None, "start_equity": None, "locked": False, "events": [], "trades_opened": 0}
        if state_path and os.path.exists(state_path):
            try:
                with open(state_path, encoding="utf-8") as f:
                    self.state.update(json.load(f))
            except (OSError, ValueError):
                pass

    # ---- helpers ----
    def trading_day(self, now: datetime) -> str:
        return (now - timedelta(hours=self.reset_hour)).date().isoformat()

    def _save(self) -> None:
        if not self.state_path:
            return
        folder = os.path.dirname(self.state_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1)
        os.replace(tmp, self.state_path)

    @property
    def locked(self) -> bool:
        return bool(self.state.get("locked"))

    @property
    def events(self) -> List[dict]:
        return list(self.state.get("events", []))

    # ---- core ----
    def update(self, now: datetime, equity: float) -> dict:
        day = self.trading_day(now)
        if self.state.get("day") != day:
            self.state.update(day=day, start_equity=equity, locked=False, trades_opened=0)
            self.state["events"] = self.state.get("events", [])[-200:]
            self._save()
        if not self.locked and self.loss_pct(equity) >= self.max_loss_pct - 1e-9:
            event = {"time": now.isoformat(), "type": "daily_lock", "day": day,
                     "loss_pct": round(self.loss_pct(equity), 4), "equity": equity,
                     "start_equity": self.state["start_equity"]}
            self.state["locked"] = True
            self.state["events"].append(event)
            self._save()
            if self.on_lock:
                self.on_lock(event)
        return self.status(equity)

    def trades_today(self, now: datetime) -> int:
        """Real trades opened on the current trading day (test trades are not counted)."""
        if self.state.get("day") != self.trading_day(now):
            return 0
        return int(self.state.get("trades_opened", 0))

    def note_trade_opened(self) -> None:
        self.state["trades_opened"] = int(self.state.get("trades_opened", 0)) + 1
        self._save()

    def set_start_equity(self, value: float) -> None:
        """Use when the real start-of-day equity is known from history (e.g. after a mid-day restart)."""
        self.state["start_equity"] = value
        self._save()

    def loss_pct(self, equity: float) -> float:
        start = self.state.get("start_equity")
        return (start - equity) / start * 100.0 if start else 0.0

    def budget_left(self, equity: float) -> float:
        start = self.state.get("start_equity")
        if not start:
            return 0.0
        return start * self.max_loss_pct / 100.0 - (start - equity)

    def can_open(self, now: datetime, equity: float, planned_risk: float) -> Tuple[bool, str]:
        self.update(now, equity)
        if self.locked:
            return False, "daily loss limit reached: trading is locked until the next trading day"
        if planned_risk > self.budget_left(equity) + 1e-9:
            return False, "planned risk exceeds the remaining daily loss budget"
        return True, ""

    def status(self, equity: float) -> dict:
        return {"day": self.state.get("day"), "start_equity": self.state.get("start_equity"),
                "loss_pct": round(self.loss_pct(equity), 4), "limit_pct": self.max_loss_pct,
                "budget_left": round(self.budget_left(equity), 2), "locked": self.locked}
