import json
from pathlib import Path

import pytest

from review_app.events import parse_lines, read_logs
from review_app import fsrs
from review_app.replay import replay

FIXTURES = Path(__file__).parents[2] / "fixtures"
CASES = json.loads((FIXTURES / "replay-cases.json").read_text())["cases"]
VECTORS = json.loads((FIXTURES / "fsrs-vectors.json").read_text())["vectors"]


def _close(a, b):
    return a == b or (isinstance(a, float) and isinstance(b, float) and abs(a - b) <= 1e-6 * max(1.0, abs(b)))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_replay_case(case):
    schedules, stats = replay(case["cards"], parse_lines(case["events"]))
    for cid, want in case["expected"]["schedules"].items():
        s = schedules[cid]
        got = {"repetitions": s.repetitions, "stability": s.stability, "difficulty": s.difficulty,
               "interval": s.interval, "due": s.due, "lastReviewedAt": s.last_reviewed_at}
        assert got.keys() == want.keys()
        assert all(_close(got[k], want[k]) for k in want), (got, want)
    assert schedules.keys() == case["expected"]["schedules"].keys()
    got_stats = {
        day: {"cardsReviewed": s.cards_reviewed, "correct": s.correct, "totalRating": s.total_rating}
        for day, s in stats.items()
    }
    assert got_stats == case["expected"]["stats"]


def test_fsrs_matches_reference_vectors():
    """fsrs.py reproduces py-fsrs 6.3.4 step by step (fixtures/make_fsrs_vectors.py)."""
    bad = []
    for v in VECTORS:
        memory = None
        for st in v["steps"]:
            memory, interval = fsrs.step(memory, st["rating"], st["gap"])
            ok = (interval == st["interval"]
                  and abs(memory.stability - st["stability"]) <= 1e-9 * st["stability"]
                  and abs(memory.difficulty - st["difficulty"]) <= 1e-9 * st["difficulty"])
            if not ok:
                bad.append((st, memory, interval))
    assert bad[:3] == []


def test_quality_to_rating():
    assert [fsrs.rating_of(q) for q in range(6)] == [1, 1, 2, 2, 3, 4]
    assert [fsrs.passed(q) for q in range(6)] == [False, False, True, True, True, True]


def test_retrievability_falls_to_90_percent_at_stability():
    schedules, _ = replay({"c1": "2026-11-01"}, parse_lines([
        '{"v":1,"id":"e1","type":"review","card_id":"c1","quality":4,"ts":"2026-11-15T01:00:00.000Z",'
        '"day":"2026-11-15","device":"phone","seq":1}']))
    s = schedules["c1"]
    assert s.retrievability("2026-11-15") == 1.0
    assert abs(fsrs.retrievability(s.stability, s.stability) - 0.9) < 1e-9
    assert schedules["c1"].retrievability("2026-12-15") < 0.9


def test_read_logs_includes_sync_conflict_copies(tmp_path):
    line = ('{{"v":1,"id":"{id}","type":"review","card_id":"c1","quality":4,'
            '"ts":"2026-11-15T01:00:00.000Z","day":"2026-11-15","device":"phone","seq":1}}')
    (tmp_path / "phone.jsonl").write_text(line.format(id="a") + "\n")
    (tmp_path / "phone.sync-conflict-20261115-010000-ABC1234.jsonl").write_text(
        line.format(id="a") + "\n" + line.format(id="b") + "\n"
    )
    (tmp_path / "notes.txt").write_text("ignored")
    events = read_logs(tmp_path)
    assert sorted(e.id for e in events) == ["a", "a", "b"]
    _, stats = replay({"c1": "2026-11-01"}, events)
    assert stats["2026-11-15"].cards_reviewed == 2
