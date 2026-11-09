"""Python port of the SM-2 spaced repetition algorithm from plugin/src/core/sm2.ts."""
from datetime import date, timedelta
from typing import TypedDict


class SM2Result(TypedDict):
    repetitions: int
    easiness_factor: float
    interval: int
    next_review_date: str  # YYYY-MM-DD


def sm2(quality: int, repetitions: int, easiness_factor: float, interval: int) -> SM2Result:
    """SM-2 algorithm. quality 0-5 (0=Again, 2=Hard, 4=Good, 5=Easy)."""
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
            new_interval = round(interval * easiness_factor)

    new_ef = easiness_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    if new_ef < 1.3:
        new_ef = 1.3

    next_date = date.today() + timedelta(days=new_interval or 0)

    return SM2Result(
        repetitions=new_repetitions,
        easiness_factor=round(new_ef, 2),
        interval=new_interval,
        next_review_date=next_date.isoformat(),
    )
