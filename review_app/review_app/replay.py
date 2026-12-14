"""Derive SM-2 schedules and daily stats by replaying review events.

The plugin implements the same rules in TypeScript; both are checked against
fixtures/replay-cases.json. Rules:

1. Dedup events by id. An undo removes its target review only if both came
   from the same device.
2. Per card, apply reviews in (ts, device, seq, id) order through sm2_step,
   starting from repetitions=0, EF=2.5, interval=0, due=creation day.
   After each applied review: due = review day + interval.
3. A passing review (quality >= 3) dated before the card's current due day,
   from a different device than the last applied review, is ignored: the card
   was already reviewed elsewhere and the second device hadn't synced yet.
   Failing reviews always apply. Same-device early reviews apply ("review all").
4. Reviews for unknown cards don't schedule anything (the card definition may
   not have synced yet) but still count in daily stats.
5. Daily stats count every surviving review, including ignored duplicates.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .events import Event, ReviewEvent, UndoEvent
from .sm2 import sm2_step

INITIAL_EF = 2.5


@dataclass
class CardSchedule:
    repetitions: int
    easiness_factor: float
    interval: int
    due: str
    last_reviewed_at: str | None = None
    last_device: str | None = None


@dataclass
class DayStats:
    cards_reviewed: int = 0
    correct: int = 0
    total_rating: int = 0


def surviving_reviews(events: list[Event]) -> list[ReviewEvent]:
    unique: dict[str, Event] = {}
    for event in events:
        unique.setdefault(event.id, event)
    reviews = {e.id: e for e in unique.values() if isinstance(e, ReviewEvent)}
    for undo in (e for e in unique.values() if isinstance(e, UndoEvent)):
        target = reviews.get(undo.target)
        if target is not None and target.device == undo.device:
            del reviews[undo.target]
    return sorted(reviews.values(), key=lambda e: (e.ts, e.device, e.seq, e.id))


def replay(
    card_created_days: dict[str, str], events: list[Event]
) -> tuple[dict[str, CardSchedule], dict[str, DayStats]]:
    """card_created_days maps card id -> creation day (YYYY-MM-DD)."""
    schedules = {
        card_id: CardSchedule(repetitions=0, easiness_factor=INITIAL_EF, interval=0, due=day)
        for card_id, day in card_created_days.items()
    }
    stats: dict[str, DayStats] = {}

    for review in surviving_reviews(events):
        day_stats = stats.setdefault(review.day, DayStats())
        day_stats.cards_reviewed += 1
        day_stats.correct += review.quality >= 3
        day_stats.total_rating += review.quality

        card = schedules.get(review.card_id)
        if card is None:
            continue
        passed = review.quality >= 3
        if (passed and review.day < card.due
                and card.last_device is not None and review.device != card.last_device):
            continue

        state = sm2_step(review.quality, card.repetitions, card.easiness_factor, card.interval)
        card.repetitions = state["repetitions"]
        card.easiness_factor = state["easiness_factor"]
        card.interval = state["interval"]
        card.due = (date.fromisoformat(review.day) + timedelta(days=state["interval"])).isoformat()
        card.last_reviewed_at = review.ts_raw
        card.last_device = review.device

    return schedules, stats
