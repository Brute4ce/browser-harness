"""Auto-parking backend.

Phone fires webhooks on car Bluetooth disconnect/connect. We resolve a zone,
ask the user to confirm via ntfy.sh, then (Phase 2) call the browser-harness
EasyPark skill to start/stop a session.

Run: uvicorn service:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import logging
import os
import time
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

from state import State
from zone_resolver import resolve_zone

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("parking")

API_TOKEN = os.environ["PARKING_API_TOKEN"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
NTFY_BASE = os.environ.get("NTFY_BASE", "https://ntfy.sh")
PUBLIC_BASE = os.environ["PUBLIC_BASE"]  # how the phone reaches *this* service
DEFAULT_PLATE = os.environ.get("DEFAULT_PLATE", "")

state = State(path=os.environ.get("STATE_PATH", "state.json"))
app = FastAPI()


def auth(authorization: Annotated[str | None, Header()] = None) -> None:
    if authorization != f"Bearer {API_TOKEN}":
        raise HTTPException(401, "bad token")


class ParkedEvent(BaseModel):
    lat: float
    lng: float
    ts: float | None = None


class DrivingEvent(BaseModel):
    ts: float | None = None


@app.post("/events/parked", dependencies=[Depends(auth)])
async def on_parked(event: ParkedEvent) -> dict:
    """Car BT disconnected — user just parked. Ask for confirmation."""
    if state.active_session():
        log.warning("parked event but session already active; ignoring")
        return {"status": "ignored", "reason": "session already active"}

    zone = resolve_zone(event.lat, event.lng)
    pending_id = state.new_pending(lat=event.lat, lng=event.lng, zone=zone)
    confirm_url = f"{PUBLIC_BASE}/actions/confirm-start?pending={pending_id}&token={API_TOKEN}"
    cancel_url = f"{PUBLIC_BASE}/actions/cancel?pending={pending_id}&token={API_TOKEN}"

    title = f"Park here? Zone {zone.code}" if zone else "Park here? Unknown zone"
    body = (
        f"{zone.name} ({event.lat:.5f}, {event.lng:.5f})"
        if zone
        else f"No zone match at {event.lat:.5f}, {event.lng:.5f} — tap Skip."
    )
    await ntfy_push(
        title=title,
        body=body,
        actions=[
            {"action": "http", "label": "Start", "url": confirm_url, "method": "POST", "clear": True},
            {"action": "http", "label": "Skip", "url": cancel_url, "method": "POST", "clear": True},
        ],
        priority=4 if zone else 3,
    )
    log.info("parked: pending=%s zone=%s", pending_id, zone)
    return {"status": "pending", "pending_id": pending_id, "zone": zone.code if zone else None}


@app.post("/events/driving", dependencies=[Depends(auth)])
async def on_driving(event: DrivingEvent) -> dict:
    """Car BT reconnected — user is driving again. Stop active session."""
    session = state.active_session()
    if not session:
        log.info("driving event but no active session; nothing to stop")
        return {"status": "noop"}

    # PHASE 2: call browser-harness EasyPark skill to stop the session.
    # For now we just mark it stopped and notify.
    state.end_session(session["id"], stopped_at=event.ts or time.time())
    await ntfy_push(
        title="Parking session stopped",
        body=f"Zone {session['zone_code']} — stub stop (Phase 2 will call EasyPark).",
        priority=2,
    )
    log.info("driving: stopped session=%s", session["id"])
    return {"status": "stopped", "session_id": session["id"]}


@app.post("/actions/confirm-start")
async def confirm_start(pending: str, token: str, request: Request) -> dict:
    if token != API_TOKEN:
        raise HTTPException(401, "bad token")
    p = state.pop_pending(pending)
    if not p:
        raise HTTPException(404, "pending not found / already actioned")
    if not p.get("zone_code"):
        await ntfy_push(title="Cannot start", body="No zone resolved for that location.", priority=3)
        return {"status": "no_zone"}

    # PHASE 2: invoke browser-harness here.
    # Sketch:
    #   subprocess.run(
    #       ["browser-harness", "-c", f"start_easypark_session(zone={p['zone_code']!r}, plate={DEFAULT_PLATE!r})"],
    #       check=True, env={**os.environ, "BH_DOMAIN_SKILLS": "1"},
    #   )
    session_id = state.start_session(zone_code=p["zone_code"], plate=DEFAULT_PLATE)
    await ntfy_push(
        title=f"Started zone {p['zone_code']}",
        body=f"Stub start ({DEFAULT_PLATE or 'no plate set'}). Phase 2 will call EasyPark.",
        priority=3,
    )
    log.info("confirm-start: session=%s zone=%s", session_id, p["zone_code"])
    return {"status": "started", "session_id": session_id}


@app.post("/actions/cancel")
async def cancel(pending: str, token: str) -> dict:
    if token != API_TOKEN:
        raise HTTPException(401, "bad token")
    state.pop_pending(pending)
    log.info("cancel: pending=%s", pending)
    return {"status": "cancelled"}


@app.get("/status")
async def status() -> dict:
    return state.snapshot()


async def ntfy_push(*, title: str, body: str, actions: list[dict] | None = None, priority: int = 3) -> None:
    headers = {"Title": title, "Priority": str(priority)}
    if actions:
        headers["Actions"] = "; ".join(_format_action(a) for a in actions)
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(f"{NTFY_BASE}/{NTFY_TOPIC}", content=body.encode(), headers=headers)
        r.raise_for_status()


def _format_action(a: dict) -> str:
    parts = [a["action"], a["label"], a["url"]]
    if a.get("method"):
        parts.append(f"method={a['method']}")
    if a.get("clear"):
        parts.append("clear=true")
    return ", ".join(parts)
