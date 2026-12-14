"""Mac-side client helpers for the CLI and the MCP server.

All generation runs on the homelab server (https://echovault.reoneo.dev/backend); this machine only
starts jobs and reads their progress — it never calls an LLM. Triage decisions are written as events
to this tool's own review log (reviews/<device>.jsonl, one writer per file); the server drops decided
cards from staged_queue.json once the log syncs to it.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

DEFAULT_BACKEND = os.getenv("ECHOVAULT_BACKEND_URL", "https://echovault.reoneo.dev/backend")
TERMINAL = {"done", "failed", "cancelled"}


def client(base: str = DEFAULT_BACKEND) -> httpx.Client:
    return httpx.Client(base_url=base.rstrip("/"), timeout=60.0, follow_redirects=True)


def start_job(c: httpx.Client, **body) -> dict:
    r = c.post("/jobs", json=body)
    if r.status_code == 422:
        raise ValueError(r.json().get("detail"))
    r.raise_for_status()
    return r.json()


def wait_job(c: httpx.Client, job_id: str, on_update=None, interval: float = 2.0, timeout: float = 3600) -> dict:
    """Poll until the job finishes. on_update(job) is called whenever a note changes status."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        job = c.get(f"/jobs/{job_id}").json()
        sig = [(n["path"], n["status"]) for n in job["notes"]]
        if on_update and sig != last:
            on_update(job)
            last = sig
        if job["status"] in TERMINAL or time.monotonic() > deadline:
            return job
        time.sleep(interval)


def store_path() -> Path:
    p = os.getenv("ECHOVAULT_STORE_PATH", "")
    if not p:
        raise RuntimeError("ECHOVAULT_STORE_PATH is not set (the vault's EchoVault/ folder)")
    return Path(p).expanduser()


def review_day(now: datetime | None = None) -> str:
    return ((now or datetime.now()) - timedelta(hours=4)).date().isoformat()  # same 4am rollover everywhere


def append_events(device: str, events: list[dict]) -> Path:
    """Append v1 events to reviews/<device>.jsonl, filling id/ts/day/device/seq."""
    store = store_path()
    log = store / "reviews" / f"{device}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    seq = 0
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                seq = max(seq, int(json.loads(line).get("seq", 0)))
            except (ValueError, json.JSONDecodeError):
                continue
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    lines = []
    for e in events:
        seq += 1
        lines.append(json.dumps({"v": 1, "id": str(uuid.uuid4()), "ts": ts, "day": review_day(),
                                 "device": device, "seq": seq, **e}, separators=(",", ":")))
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return log


def read_pending() -> list[dict]:
    """Staged cards still awaiting a decision, as this machine's synced copy sees them."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "review_app"))
    from review_app.decisions import build_deck
    from review_app.events import read_logs

    store = store_path()
    try:
        staged = json.loads((store / "staged_queue.json").read_text()).get("pending", [])
        cards = json.loads((store / "flashcards.json").read_text()).get("cards", [])
    except FileNotFoundError:
        return []
    events = read_logs(store / "reviews") if (store / "reviews").exists() else []
    return build_deck(cards, staged, events)[1]
