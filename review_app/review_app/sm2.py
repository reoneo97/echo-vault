"""SM-2 spaced repetition. Must stay identical to plugin/src/core/sm2.ts and backend/app/sm2.py.

All three are checked against the shared vectors in fixtures/sm2-vectors.json.
"""
import math
from datetime import date, timedelta
from typing import TypedDict


class SM2State(TypedDict):
    repetitions: int
    easiness_factor: float
    interval: int


class SM2Result(TypedDict):
    repetitions: int
    easiness_factor: float
    interval: int
    next_review_date: str  # YYYY-MM-DD


def _round_half_up(x: float) -> int:
    # Python's round() is half-to-even; JS Math.round is half-up. Use the JS rule.
    return math.floor(x + 0.5)


def sm2_step(quality: int, repetitions: int, easiness_factor: float, interval: int) -> SM2State:
    """Pure SM-2 step. quality 0-5 (0=Again, 2=Hard, 4=Good, 5=Easy)."""
    if quality < 3:
        new_repetitions = 0
        new_interval = 0
    else:
        new_repetitions = repetitions + 1
        if repetitions == 0:
            new_interval = 1
        elif repetitions == 1:
            new_interval = 6
        else:
            new_interval = _round_half_up(interval * easiness_factor)

    new_ef = easiness_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    if new_ef < 1.3:
        new_ef = 1.3

    return SM2State(
        repetitions=new_repetitions,
        easiness_factor=_round_half_up(new_ef * 100) / 100,
        interval=new_interval,
    )


def sm2(quality: int, repetitions: int, easiness_factor: float, interval: int) -> SM2Result:
    """SM-2 step scheduled from today's date."""
    state = sm2_step(quality, repetitions, easiness_factor, interval)
    next_date = date.today() + timedelta(days=state["interval"])
    return SM2Result(**state, next_review_date=next_date.isoformat())
