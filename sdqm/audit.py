"""Append-only audit log (JSON lines) for order attempts, rejections, executions and safety events."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

_SECRET_WORDS = ("password", "passwd", "secret", "token")


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[hidden]" if any(w in str(k).lower() for w in _SECRET_WORDS) else _clean(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


class AuditLog:
    def __init__(self, path: str):
        self.path = path
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)

    def log(self, event: str, version: str = "", **fields: Any) -> Dict[str, Any]:
        record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, "version": version, **_clean(fields)}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        return record

    def read(self) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
