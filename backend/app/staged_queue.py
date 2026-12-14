"""Staged queue: generated cards awaiting triage.

Written only on the homelab server: generation jobs (app/jobs.py) append, and
staged_compact.py removes decided cards. Devices accept/reject by writing events to
their own review logs. The Mac plugin copies accepted cards into flashcards.json
(it is the sole writer of that file); the server then drops them from the queue.

File: {ECHOVAULT_STORE_PATH}/staged_queue.json
Shape: {"version": 1, "pending": [...cards...]}

Each pending card has all FlashcardPair fields plus:
  id           — unique string ID
  source_note  — vault-relative path
  generated_at — ISO timestamp
  generated_by — who asked for the job: "web" | "plugin" | "cli" | "mcp" | "background"
  session_id   — batch session for grouping in MLflow
"""
import asyncio
import json
import threading
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import settings
from .tools.card_store import _store_path as _card_store_path

logger = logging.getLogger(__name__)

STAGED_QUEUE_FILENAME = "staged_queue.json"

_write_lock = asyncio.Lock()
# Every staged_queue.json write in this process holds this (generation jobs append, compaction removes).
# The server is the only machine that writes the file; devices record decisions as events instead.
QUEUE_LOCK = threading.Lock()


def _store_path() -> Path:
    return _card_store_path()


def load_staged(store: Path) -> dict:
    path = store / STAGED_QUEUE_FILENAME
    if not path.exists():
        return {"version": 1, "pending": []}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("staged_queue.json unreadable, starting fresh")
        return {"version": 1, "pending": []}


def save_staged(store: Path, data: dict) -> None:
    store.mkdir(parents=True, exist_ok=True)
    tmp = store / (STAGED_QUEUE_FILENAME + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, store / STAGED_QUEUE_FILENAME)


def append_staged(cards: list[dict], *, generated_by: str, session_id: str = "") -> list[dict]:
    """Write a batch of generated cards into staged_queue.json (sync). Returns the staged items."""
    store = _store_path()
    with QUEUE_LOCK:
        return _append_locked(store, cards, generated_by=generated_by, session_id=session_id)


def _append_locked(store: Path, cards: list[dict], *, generated_by: str, session_id: str) -> list[dict]:
    data = load_staged(store)
    added = []
    now = datetime.now(timezone.utc).isoformat()
    for card in cards:
        staged_card = {
            "id": str(uuid.uuid4()),
            "generated_at": now,
            "generated_by": generated_by,
            "session_id": session_id,
            **card,
        }
        data["pending"].append(staged_card)
        added.append(staged_card)
    save_staged(store, data)
    logger.info("staged_queue: appended %d cards (by=%s)", len(cards), generated_by)
    return added


async def append_staged_async(cards: list[dict], *, generated_by: str, session_id: str = "") -> None:
    """Async-safe variant with write lock for concurrent route handlers."""
    async with _write_lock:
        append_staged(cards, generated_by=generated_by, session_id=session_id)


def list_pending() -> list[dict]:
    return load_staged(_store_path())["pending"]
