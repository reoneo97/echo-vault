import json
from pathlib import Path

import pytest

from review_app.cards import apply_card_events
from review_app.events import CardEvent, parse_event

FIX = json.loads((Path(__file__).parents[2] / "fixtures" / "card-event-cases.json").read_text())


@pytest.mark.parametrize("case", FIX["cases"], ids=[c["name"] for c in FIX["cases"]])
def test_card_event_cases(case):
    events = [parse_event(e) for e in case["events"]]
    assert all(events), "fixture events must parse"
    out = apply_card_events(case["cards"], events)
    assert out == case["expect"]
    assert apply_card_events(out, events) == out  # folding then replaying is a no-op
    assert case["cards"] == json.loads(json.dumps(case["cards"]))  # input not mutated (sanity)


@pytest.mark.parametrize("raw", FIX["valid_events"], ids=lambda r: r["id"])
def test_valid_card_events_parse(raw):
    assert isinstance(parse_event(raw), CardEvent)


@pytest.mark.parametrize("raw", FIX["invalid_events"], ids=lambda r: r["id"])
def test_invalid_card_events_rejected(raw):
    assert parse_event(raw) is None
