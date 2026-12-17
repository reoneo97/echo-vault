"""The deck as every device sees it, read on the server.

flashcards.json (written by the Mac plugin) + staged cards accepted on any device + card
create/edit/delete events, with FSRS schedules replayed from every device's review log.
Same code the review app uses (review_app package), so the tutor and the web UI agree.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from review_app.decisions import build_deck
from review_app.events import Event, ReviewEvent, read_logs
from review_app.insights import topic_of
from review_app.replay import CardSchedule, replay, surviving_reviews

from .config import settings
from .tools.card_store import _store_path

DAY_ROLLOVER_HOURS = 4  # same as the plugin and web app: reviews before 4am count toward the previous day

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


def review_day(now: datetime | None = None) -> str:
    """The reviewer's current day (YYYY-MM-DD) in their time zone, with the 4am rollover."""
    now = now or datetime.now(ZoneInfo(settings.user_timezone))
    return (now.astimezone(ZoneInfo(settings.user_timezone)) - timedelta(hours=DAY_ROLLOVER_HOURS)).date().isoformat()


def topic_stats(deck: DeckState, day: str | None = None) -> list[dict]:
    """Per topic: card count, how many have been reviewed, predicted retention today (mean FSRS
    retrievability of reviewed cards; None if none reviewed) and mean difficulty (1-10)."""
    day = day or review_day()
    groups: dict[str, list[CardSchedule]] = {}
    for c in deck.cards:
        groups.setdefault(topic_of(c), []).append(deck.schedules[c["id"]])
    out = []
    for topic, scheds in groups.items():
        seen = [s for s in scheds if s.stability is not None]
        out.append({
            "topic": topic, "cards": len(scheds), "reviewed": len(seen),
            "retention": round(sum(s.retrievability(day) for s in seen) / len(seen), 3) if seen else None,
            "avg_difficulty": round(sum(s.difficulty for s in seen) / len(seen), 2) if seen else None,
        })
    return out
