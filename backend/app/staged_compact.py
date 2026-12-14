"""Server-side cleanup of staged_queue.json.

The server is the only writer of staged_queue.json and staged_archive.jsonl: generation jobs
append, and this module removes cards once they are decided. Devices only record accept/reject
events in their own review logs; nobody else rewrites the queue (one writer per file — two
machines rewriting one file over Syncthing loses data).

A staged card leaves the queue when:
  - it is already in flashcards.json (the Mac plugin folded it in) — archived as accepted;
  - its winning decision is a reject;
  - it was accepted and later deleted by a card event (it will never reach flashcards.json).
An accepted card that is not in flashcards.json yet stays queued: every device still sees it
as accepted (build_deck), and the plugin needs it to write the card into flashcards.json.

Archive lines have the same shape the plugin used to write (plugin/src/core/staged.ts).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from review_app.cards import card_events
from review_app.decisions import winning_decisions

from .deck import load_events, read_json
from .staged_queue import QUEUE_LOCK, STAGED_QUEUE_FILENAME, load_staged, save_staged

logger = logging.getLogger(__name__)

ARCHIVE_VERSION = 1
ARCHIVE_FILENAME = "staged_archive.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def plan_compaction(queue: list[dict], deck_ids: set[str], events) -> tuple[list[dict], list[dict]]:
    """Return (items to keep, archive records for items to remove). Pure; see module docstring."""
    winners = winning_decisions(events)
    deleted = {e.card_id for e in card_events(events) if e.action == "delete"}
    keep: list[dict] = []
    archived: list[dict] = []
    now = _now()
    for item in queue:
        cid = item.get("id")
        d = winners.get(cid)
        if cid in deck_ids:
            decision = "accept"
        elif d is None:
            keep.append(item)
            continue
        elif d.decision == "reject":
            decision = "reject"
        elif cid in deleted:
            decision = "accept"
        else:
            keep.append(item)  # accepted, waiting for the plugin to write it into flashcards.json
            continue
        archived.append({
            "v": ARCHIVE_VERSION, "card_id": cid, "decision": decision,
            "decided_at": d.ts_raw if d else None, "decided_on": d.device if d else None,
            "decision_event_id": d.id if d else None,
            "reasons": list(d.reasons) if d else [], "comment": d.comment if d else "",
            "archived_at": now, "item": item,
        })
    return keep, archived


def compact(store: Path) -> int:
    """Move decided cards from staged_queue.json to staged_archive.jsonl. Returns cards removed."""
    if not (store / STAGED_QUEUE_FILENAME).exists():
        return 0
    events = load_events(store)
    deck_ids = {c.get("id") for c in read_json(store / "flashcards.json", {"cards": []}).get("cards", [])}
    with QUEUE_LOCK:
        data = load_staged(store)
        keep, archived = plan_compaction(data["pending"], deck_ids, events)
        if not archived:
            return 0
        # Archive first: a crash before the queue rewrite re-archives on the next run (consumers dedup by id)
        with (store / ARCHIVE_FILENAME).open("a", encoding="utf-8") as fh:
            for rec in archived:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        save_staged(store, {**data, "pending": keep})
    logger.info("compacted staged queue: %d archived, %d still pending", len(archived), len(keep))
    return len(archived)
