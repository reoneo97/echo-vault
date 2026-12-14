"""The deck as every device sees it, read on the server.

flashcards.json (written by the Mac plugin) + staged cards accepted on any device + card
create/edit/delete events, with SM-2 schedules replayed from every device's review log.
Same code the review app uses (review_app package), so the tutor and the web UI agree.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from review_app.decisions import build_deck
from review_app.events import Event, ReviewEvent, read_logs
from review_app.replay import CardSchedule, replay, surviving_reviews

from .tools.card_store import _store_path

logger = logging.getLogger(__name__)


def read_json(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as e:  # mid-sync or corrupt: treat as empty this time
        logger.warning("could not read %s: %s", path.name, e)
        return default


def load_events(store: Path) -> list[Event]:
    reviews = store / "reviews"
    return read_logs(reviews) if reviews.exists() else []


@dataclass
class DeckState:
    store: Path
    cards: list[dict]                    # live deck (flashcards.json + accepted staged + card events)
    pending: list[dict]                  # staged items still awaiting a decision
    schedules: dict[str, CardSchedule]
    events: list[Event]

    def card(self, card_id: str) -> dict | None:
        return next((c for c in self.cards if c.get("id") == card_id), None)

    def reviews(self) -> list[ReviewEvent]:
        return surviving_reviews(self.events)


def load_deck(store: Path | None = None) -> DeckState:
    store = store or _store_path()
    events = load_events(store)
    flashcards = read_json(store / "flashcards.json", {"cards": []}).get("cards", [])
    staged = read_json(store / "staged_queue.json", {"pending": []}).get("pending", [])
    cards, pending = build_deck(flashcards, staged, events)
    created = {c["id"]: (c.get("createdAt") or "1970-01-01")[:10] for c in cards}
    schedules, _ = replay(created, events)
    return DeckState(store, cards, pending, schedules, events)
