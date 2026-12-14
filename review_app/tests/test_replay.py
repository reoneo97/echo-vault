import json
from pathlib import Path

import pytest

from review_app.events import parse_lines, read_logs
from review_app.replay import replay
from review_app.sm2 import sm2_step

FIXTURES = Path(__file__).parents[2] / "fixtures"
CASES = json.loads((FIXTURES / "replay-cases.json").read_text())["cases"]
VECTORS = json.loads((FIXTURES / "sm2-vectors.json").read_text())["vectors"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_replay_case(case):
    schedules, stats = replay(case["cards"], parse_lines(case["events"]))
    got_schedules = {
        cid: {
            "repetitions": s.repetitions,
            "easinessFactor": s.easiness_factor,
            "interval": s.interval,
            "due": s.due,
            "lastReviewedAt": s.last_reviewed_at,
        }
        for cid, s in schedules.items()
    }
    got_stats = {
        day: {"cardsReviewed": s.cards_reviewed, "correct": s.correct, "totalRating": s.total_rating}
        for day, s in stats.items()
    }
    assert got_schedules == case["expected"]["schedules"]
    assert got_stats == case["expected"]["stats"]


def test_sm2_matches_shared_vectors():
    bad = []
    for v in VECTORS:
        i, out = v["in"], v["out"]
        got = sm2_step(i["quality"], i["repetitions"], i["easinessFactor"], i["interval"])
        if (got["repetitions"], got["easiness_factor"], got["interval"]) != (
            out["repetitions"], out["easinessFactor"], out["interval"]
        ):
            bad.append(v)
    assert bad[:3] == []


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
