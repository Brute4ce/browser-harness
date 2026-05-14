"""Tiny JSON-file state. Single user, single session at a time."""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Any

from zone_resolver import Zone


class State:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        if not self.path.exists():
            self._write({"pending": {}, "session": None, "history": []})

    def _read(self) -> dict[str, Any]:
        return json.loads(self.path.read_text())

    def _write(self, data: dict[str, Any]) -> None:
        self.path.write_text(json.dumps(data, indent=2))

    def new_pending(self, *, lat: float, lng: float, zone: Zone | None) -> str:
        data = self._read()
        pid = secrets.token_urlsafe(8)
        data["pending"][pid] = {
            "lat": lat,
            "lng": lng,
            "zone_code": zone.code if zone else None,
            "zone_name": zone.name if zone else None,
            "created_at": time.time(),
        }
        self._write(data)
        return pid

    def pop_pending(self, pid: str) -> dict[str, Any] | None:
        data = self._read()
        p = data["pending"].pop(pid, None)
        self._write(data)
        return p

    def start_session(self, *, zone_code: str, plate: str) -> str:
        data = self._read()
        sid = secrets.token_urlsafe(8)
        data["session"] = {
            "id": sid,
            "zone_code": zone_code,
            "plate": plate,
            "started_at": time.time(),
        }
        self._write(data)
        return sid

    def active_session(self) -> dict[str, Any] | None:
        return self._read().get("session")

    def end_session(self, sid: str, *, stopped_at: float) -> None:
        data = self._read()
        s = data.get("session")
        if not s or s["id"] != sid:
            return
        s["stopped_at"] = stopped_at
        data["history"].append(s)
        data["session"] = None
        self._write(data)

    def snapshot(self) -> dict[str, Any]:
        return self._read()
