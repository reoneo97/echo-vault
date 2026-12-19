"""FSRS-6 spaced repetition, applied by calendar day. Must stay identical to plugin/src/core/fsrs.ts;
both are checked against fixtures/fsrs-vectors.json, which fixtures/make_fsrs_vectors.py generates from
the reference implementation (py-fsrs 6.3.4, default parameters).

A card's memory is two numbers:
  stability  — days until recall probability falls to 90%
  difficulty — 1 (easy) to 10 (hard)
Retrievability R = (1 + FACTOR * days_since_review / stability) ** DECAY is the predicted recall chance.

Deliberate differences from the reference scheduler, so every device replays to the same schedule:
- Days, not timestamps: elapsed time is whole calendar days between review days.
- No minute-level learning steps and no interval fuzz.
- "Again" brings the card back the same day (interval 0). A second review that day uses FSRS's
  short-term stability formula, as the reference does for reviews less than a day apart.

Ratings come from the event log's quality 0-5: 0-1 Again, 2-3 Hard, 4 Good, 5 Easy.
Hard is a pass (recalled with effort), as in Anki/FSRS.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

PARAMS = (
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
)
DESIRED_RETENTION = 0.9
MAX_INTERVAL = 36500
DECAY = -PARAMS[20]
FACTOR = 0.9 ** (1 / DECAY) - 1
S_MIN = 0.001
D_MIN, D_MAX = 1.0, 10.0

AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4
PASS_QUALITY = 2


def rating_of(quality: int) -> int:
    return AGAIN if quality <= 1 else HARD if quality <= 3 else GOOD if quality == 4 else EASY


def passed(quality: int) -> bool:
    return quality >= PASS_QUALITY


@dataclass(frozen=True)
class Memory:
    stability: float
    difficulty: float


def retrievability(stability: float, elapsed_days: float) -> float:
    return (1 + FACTOR * max(0.0, elapsed_days) / stability) ** DECAY


def _round_half_up(x: float) -> int:
    return math.floor(x + 0.5)  # JS Math.round; Python's round() is half-to-even


def _clamp_d(d: float) -> float:
    return min(max(d, D_MIN), D_MAX)


def _initial_difficulty(rating: int) -> float:
    return PARAMS[4] - math.exp(PARAMS[5] * (rating - 1)) + 1


def next_interval(stability: float) -> int:
    days = stability / FACTOR * (DESIRED_RETENTION ** (1 / DECAY) - 1)
    return min(max(_round_half_up(days), 1), MAX_INTERVAL)


def _short_term_stability(s: float, rating: int) -> float:
    inc = math.exp(PARAMS[17] * (rating - 3 + PARAMS[18])) * s ** -PARAMS[19]
    if rating >= HARD:
        inc = max(inc, 1.0)
    return max(s * inc, S_MIN)


def _next_difficulty(d: float, rating: int) -> float:
    delta = -(PARAMS[6] * (rating - 3))
    damped = d + (10.0 - d) * delta / 9.0
    return _clamp_d(PARAMS[7] * _initial_difficulty(EASY) + (1 - PARAMS[7]) * damped)


def _next_stability(d: float, s: float, r: float, rating: int) -> float:
    if rating == AGAIN:
        long_term = (PARAMS[11] * d ** -PARAMS[12] * ((s + 1) ** PARAMS[13] - 1)
                     * math.exp((1 - r) * PARAMS[14]))
        out = min(long_term, s / math.exp(PARAMS[17] * PARAMS[18]))
    else:
        hard_penalty = PARAMS[15] if rating == HARD else 1.0
        easy_bonus = PARAMS[16] if rating == EASY else 1.0
        out = s * (1 + math.exp(PARAMS[8]) * (11 - d) * s ** -PARAMS[9]
                   * (math.exp((1 - r) * PARAMS[10]) - 1) * hard_penalty * easy_bonus)
    return max(out, S_MIN)


def step(memory: Memory | None, rating: int, elapsed_days: int) -> tuple[Memory, int]:
    """One review. memory=None for a card's first review. Returns (new memory, interval in days)."""
    if memory is None:
        new = Memory(max(PARAMS[rating - 1], S_MIN), _clamp_d(_initial_difficulty(rating)))
    elif elapsed_days < 1:
        new = Memory(_short_term_stability(memory.stability, rating), _next_difficulty(memory.difficulty, rating))
    else:
        r = retrievability(memory.stability, elapsed_days)
        new = Memory(_next_stability(memory.difficulty, memory.stability, r, rating),
                     _next_difficulty(memory.difficulty, rating))
    return new, 0 if rating == AGAIN else next_interval(new.stability)
