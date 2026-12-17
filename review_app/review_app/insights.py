"""Learning statistics for the Stats page, computed from the replayed deck (see replay.py, fsrs.py).

Definitions
- predicted retention: mean FSRS retrievability today over cards reviewed at least once.
- actual retention (30 days): share of passing reviews (Hard/Good/Easy) in the last 30 days, leaving out
  each card's first-ever review (that one measures learning, not remembering).
- maturity: new = never reviewed, learning = interval < 21 days, mature = interval >= 21 days.
- struggling ("leech"): a card forgotten (rated Again) at least LEECH_LAPSES times.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import fsrs
from .events import ReviewEvent
from .replay import CardSchedule

MATURE_DAYS = 21
LEECH_LAPSES = 3
WINDOW_DAYS = 30
RECALL_BINS = ((0.0, 0.7, "< 70%"), (0.7, 0.8, "70–80%"), (0.8, 0.9, "80–90%"), (0.9, 0.95, "90–95%"),
               (0.95, 1.01, "95%+"))


def topic_of(card: dict) -> str:
    """Top two folders of the card's source note under knowledge/, e.g. knowledge/ml/llm/x.md -> ml/llm."""
    parts = (card.get("sourceNotePath") or "").split("/")
    if parts and parts[0] == "knowledge":
        parts = parts[1:]
    return "/".join(parts[:-1][:2]) or "(no folder)"


def _maturity(s: CardSchedule) -> str:
    if s.stability is None:
        return "new"
    return "mature" if s.interval >= MATURE_DAYS else "learning"


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _r(x: float | None, nd: int = 3) -> float | None:
    return None if x is None else round(x, nd)


def build(cards: list[dict], schedules: dict[str, CardSchedule], reviews: list[ReviewEvent], today: str) -> dict:
    """`reviews` are the surviving reviews in replay order (replay.surviving_reviews)."""
    since = (date.fromisoformat(today) - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    week_end = (date.fromisoformat(today) + timedelta(days=6)).isoformat()
    deck_ids = {c["id"] for c in cards}

    # Per card: lapses (all time); retention-eligible reviews in the window (not the card's first)
    lapses: dict[str, int] = {}
    last_lapse: dict[str, str] = {}
    window: dict[str, list[bool]] = {}
    seen: set[str] = set()
    reviews_in_window = 0
    for r in reviews:
        if r.card_id not in deck_ids:
            continue
        if r.day >= since:
            reviews_in_window += 1
        if not fsrs.passed(r.quality):
            lapses[r.card_id] = lapses.get(r.card_id, 0) + 1
            last_lapse[r.card_id] = r.day
        if r.card_id in seen and r.day >= since:
            window.setdefault(r.card_id, []).append(fsrs.passed(r.quality))
        seen.add(r.card_id)

    recall = {c["id"]: schedules[c["id"]].retrievability(today) for c in cards}
    reviewed = [c for c in cards if schedules[c["id"]].stability is not None]

    def pass_rate(ids) -> float | None:
        outcomes = [ok for i in ids for ok in window.get(i, [])]
        return _mean([1.0 if ok else 0.0 for ok in outcomes])

    maturity = {"new": 0, "learning": 0, "mature": 0}
    for c in cards:
        maturity[_maturity(schedules[c["id"]])] += 1

    difficulty = [0] * 9  # bins [1,2) ... [9,10]
    for c in reviewed:
        difficulty[min(8, int(schedules[c["id"]].difficulty) - 1)] += 1

    recall_bins = [{"label": label, "cards": sum(1 for c in reviewed if lo <= recall[c["id"]] < hi)}
                   for lo, hi, label in RECALL_BINS]

    groups: dict[str, list[dict]] = {}
    for c in cards:
        groups.setdefault(topic_of(c), []).append(c)
    topics = []
    for topic, cs in groups.items():
        rev = [c for c in cs if schedules[c["id"]].stability is not None]
        topics.append({
            "topic": topic,
            "cards": len(cs),
            "reviewed": len(rev),
            "due": sum(1 for c in cs if schedules[c["id"]].due <= today),
            "retention": _r(_mean([recall[c["id"]] for c in rev])),
            "pass_rate": _r(pass_rate([c["id"] for c in cs])),
            "avg_difficulty": _r(_mean([schedules[c["id"]].difficulty for c in rev]), 2),
            "lapses": sum(lapses.get(c["id"], 0) for c in cs),
        })
    topics.sort(key=lambda t: (t["retention"] is None, t["retention"] or 0, t["topic"]))

    leeches = sorted(
        (c for c in cards if lapses.get(c["id"], 0) >= LEECH_LAPSES),
        key=lambda c: (-lapses[c["id"]], -(schedules[c["id"]].difficulty or 0)),
    )[:20]

    return {
        "summary": {
            "cards": len(cards),
            "reviewed": len(reviewed),
            "due_today": sum(1 for c in cards if schedules[c["id"]].due <= today),
            "due_week": sum(1 for c in cards if schedules[c["id"]].due <= week_end),
            "predicted_retention": _r(_mean([recall[c["id"]] for c in reviewed])),
            "actual_retention": _r(pass_rate(deck_ids)),
            "retention_reviews": sum(len(v) for v in window.values()),
            "reviews_30d": reviews_in_window,
            "target_retention": fsrs.DESIRED_RETENTION,
        },
        "maturity": maturity,
        "difficulty": difficulty,
        "recall": recall_bins,
        "topics": topics,
        "leeches": [{
            "id": c["id"],
            "question": c.get("question", ""),
            "source_note": c.get("sourceNotePath", ""),
            "lapses": lapses[c["id"]],
            "difficulty": _r(schedules[c["id"]].difficulty, 1),
            "last_forgotten": last_lapse[c["id"]],
        } for c in leeches],
    }
