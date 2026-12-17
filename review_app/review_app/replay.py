"""Derive FSRS schedules and daily stats by replaying review events.

The plugin implements the same rules in TypeScript; both are checked against
fixtures/replay-cases.json. Rules:

1. Dedup events by id. An undo removes its target review only if both came
   from the same device.
2. Per card, apply reviews in (ts, device, seq, id) order through fsrs.step (see fsrs.py), starting
   from no memory, due=creation day. Elapsed time = whole days since the last applied review's day.
   After each applied review: due = review day + interval (Again: interval 0, due the same day).
3. A passing review (quality >= 2, i.e. Hard/Good/Easy) dated before the card's current due day,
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
from . import fsrs


@dataclass
class CardSchedule:
    due: str
    repetitions: int = 0  # passing reviews in a row
    stability: float | None = None  # None until the first review
    difficulty: float | None = None
    interval: int = 0
    last_review_day: str | None = None
    last_reviewed_at: str | None = None
    last_device: str | None = None

    def retrievability(self, day: str) -> float | None:
        """Predicted chance of recalling the card on `day` (None if never reviewed)."""
        if self.stability is None or self.last_review_day is None:
            return None
        elapsed = (date.fromisoformat(day) - date.fromisoformat(self.last_review_day)).days
        return fsrs.retrievability(self.stability, elapsed)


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
        card_id: CardSchedule(due=day)
        for card_id, day in card_created_days.items()
    }
    stats: dict[str, DayStats] = {}

    for review in surviving_reviews(events):
        day_stats = stats.setdefault(review.day, DayStats())
        day_stats.cards_reviewed += 1
        day_stats.correct += fsrs.passed(review.quality)
        day_stats.total_rating += review.quality

        card = schedules.get(review.card_id)
        if card is None:
            continue
        passed = fsrs.passed(review.quality)
        if (passed and review.day < card.due
                and card.last_device is not None and review.device != card.last_device):
            continue

        memory = None if card.stability is None else fsrs.Memory(card.stability, card.difficulty)
        elapsed = 0 if card.last_review_day is None else (
            date.fromisoformat(review.day) - date.fromisoformat(card.last_review_day)).days
        memory, interval = fsrs.step(memory, fsrs.rating_of(review.quality), elapsed)
        card.stability, card.difficulty, card.interval = memory.stability, memory.difficulty, interval
        card.repetitions = card.repetitions + 1 if passed else 0
        card.due = (date.fromisoformat(review.day) + timedelta(days=interval)).isoformat()
        card.last_review_day = review.day
        card.last_reviewed_at = review.ts_raw
        card.last_device = review.device

    return schedules, stats
