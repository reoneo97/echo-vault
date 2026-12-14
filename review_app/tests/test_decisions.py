import json
from pathlib import Path

import pytest

from review_app.decisions import build_deck
from review_app.events import parse_event

CASES = json.loads((Path(__file__).parents[2] / "fixtures" / "staged-cases.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_staged_cases(case):
    events = [parse_event(e) for e in case["events"]]
    assert all(events)
    deck, pending = build_deck(case["cards"], case["staged"], events)
    assert sorted(c["id"] for c in deck) == sorted(case["deck"])
    assert [p["id"] for p in pending] == case["pending"]
    by_id = {c["id"]: c for c in deck}
    for card_id, fields in case.get("deck_cards", {}).items():
        for k, v in fields.items():
            if v is None:
                assert k not in by_id[card_id], (card_id, k)
            else:
                assert by_id[card_id][k] == v, (card_id, k)


FIX = json.loads((Path(__file__).parents[2] / "fixtures" / "staged-cases.json").read_text())


def test_decision_parsing_matches_spec():
    assert all(parse_event(e) is not None for e in FIX["valid_decisions"])
    assert all(parse_event(e) is None for e in FIX["invalid_decisions"])
    e = parse_event({**FIX["valid_decisions"][0], "reasons": ["too-easy"], "comment": "hi"})
    assert e.reasons == ("too-easy",) and e.comment == "hi"
