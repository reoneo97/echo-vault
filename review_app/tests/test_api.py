import json

import pytest
from fastapi.testclient import TestClient

from review_app.api import app

CARDS = [
    {"id": "c1", "type": "qa", "question": "What is **RoPE**?", "answer": "Rotary embeddings",
     "sourceNotePath": "knowledge/ml/rope.md", "createdAt": "2026-11-01T10:00:00.000Z"},
    {"id": "c2", "type": "mcq", "question": "Pick one", "answer": "B", "choices": ["A", "B"], "correctIndex": 1,
     "createdAt": "2026-11-20T10:00:00.000Z"},
    {"id": "c3", "type": "tf", "question": "True?", "answer": "True", "correctValue": True,
     "createdAt": "2026-11-01T10:00:00.000Z"},
]


def event(id, card="c1", quality=4, day="2026-11-15", device="phone", ts="2026-11-15T01:00:00.000Z", seq=1):
    return {"v": 1, "id": id, "type": "review", "card_id": card, "quality": quality,
            "ts": ts, "day": day, "device": device, "seq": seq}


@pytest.fixture
def store(tmp_path, monkeypatch):
    (tmp_path / "flashcards.json").write_text(json.dumps({"version": 1, "cards": CARDS}))
    monkeypatch.setenv("ECHOVAULT_STORE_PATH", str(tmp_path))
    return tmp_path


@pytest.fixture
def client(store):
    return TestClient(app)


def test_queue_returns_due_cards_with_rendered_markdown(client):
    body = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert [c["id"] for c in body["cards"]] == ["c1", "c3"]  # c2 created later, not due yet
    assert "<strong>RoPE</strong>" in body["cards"][0]["question_html"]
    assert body["cards"][1]["correct_value"] is True


def test_queue_all_includes_not_due(client):
    body = client.get("/api/queue", params={"today": "2026-11-15", "all": "true"}).json()
    assert {c["id"] for c in body["cards"]} == {"c1", "c2", "c3"}
    mcq = next(c for c in body["cards"] if c["id"] == "c2")
    assert mcq["choices"] == ["A", "B"] and mcq["correct_index"] == 1


def test_posted_review_reschedules_card(client, store):
    resp = client.post("/api/events", json={"events": [event("e1")]}).json()
    assert resp["accepted"] == ["e1"]
    assert (store / "reviews" / "phone.jsonl").exists()
    body = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert [c["id"] for c in body["cards"]] == ["c3"]


def test_post_is_idempotent(client, store):
    client.post("/api/events", json={"events": [event("e1")]})
    resp = client.post("/api/events", json={"events": [event("e1"), event("e2", card="c3", seq=2)]}).json()
    assert resp == {"accepted": ["e2"], "duplicates": ["e1"], "rejected": []}
    lines = (store / "reviews" / "phone.jsonl").read_text().splitlines()
    assert len(lines) == 2


def test_rejects_other_devices_and_invalid_events(client, store):
    resp = client.post("/api/events", json={"events": [event("m1", device="mac"), {"v": 1, "id": "bad"}]}).json()
    assert resp["rejected"] == ["m1", "bad"]
    assert not (store / "reviews" / "phone.jsonl").exists()


def test_future_timestamp_is_clamped(client, store):
    client.post("/api/events", json={"events": [event("e1", ts="2099-01-01T00:00:00.000Z")]})
    written = json.loads((store / "reviews" / "phone.jsonl").read_text())
    assert written["ts"] < "2099"
    assert "received_at" in written


def test_mac_reviews_are_visible_to_phone(client, store):
    (store / "reviews").mkdir()
    (store / "reviews" / "mac.jsonl").write_text(json.dumps(event("m1", device="mac")) + "\n")
    body = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert [c["id"] for c in body["cards"]] == ["c3"]


def test_stats_today_and_streak(client, store):
    (store / "reviews").mkdir()
    lines = [event("a", day="2026-11-13", ts="2026-11-13T01:00:00.000Z"),
             event("b", card="c3", day="2026-11-14", ts="2026-11-14T01:00:00.000Z", quality=2),
             event("c", card="c3", day="2026-11-15", ts="2026-11-15T01:00:00.000Z", quality=5)]
    (store / "reviews" / "phone.jsonl").write_text("\n".join(json.dumps(e) for e in lines) + "\n")
    body = client.get("/api/stats", params={"today": "2026-11-15"}).json()
    assert body["today"] == {"cards_reviewed": 1, "correct": 1, "total_rating": 5}
    assert body["streak"] == 3
    assert body["total_cards"] == 3
    # streak survives a not-yet-reviewed today
    assert client.get("/api/stats", params={"today": "2026-11-16"}).json()["streak"] == 3


def test_missing_store_is_empty_not_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHOVAULT_STORE_PATH", str(tmp_path))
    body = TestClient(app).get("/api/queue", params={"today": "2026-11-15"}).json()
    assert body == {"cards": [], "total_cards": 0}


STAGED = [
    {"id": "s1", "type": "basic", "question": "Staged *one*", "answer": "A1", "source_note": "n.md"},
    {"id": "s2", "type": "multiple_choice", "question": "Pick", "answer": "Y", "options": ["X", "Y"],
     "correct_answer": "Y", "source_note": "n.md"},
]


def decision(id, card, kind="accept", seq=10):
    return {"v": 1, "id": id, "type": kind, "card_id": card, "ts": "2026-11-15T02:00:00.000Z",
            "day": "2026-11-15", "device": "phone", "seq": seq}


def test_staged_triage_from_phone(client, store):
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": STAGED}))
    body = client.get("/api/staged").json()
    assert [c["id"] for c in body["cards"]] == ["s1", "s2"]
    assert "<em>one</em>" in body["cards"][0]["question_html"]
    assert body["cards"][1]["choices"] == ["X", "Y"]

    resp = client.post("/api/events", json={"events": [decision("d1", "s1"), decision("d2", "s2", "reject", 11)]})
    assert resp.json()["accepted"] == ["d1", "d2"]
    assert client.get("/api/staged").json()["cards"] == []

    queue = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert [c["id"] for c in queue["cards"]] == ["c1", "c3", "s1"]  # accepted card is due on its accept day
    stats = client.get("/api/stats", params={"today": "2026-11-15"}).json()
    assert stats["total_cards"] == 4 and stats["staged_count"] == 0

    # Reviewing the accepted card works before the Mac has folded it into flashcards.json
    client.post("/api/events", json={"events": [event("r1", card="s1", seq=12, ts="2026-11-15T03:00:00.000Z")]})
    queue = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert "s1" not in [c["id"] for c in queue["cards"]]


def test_triage_edit_then_accept(client, store):
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": STAGED}))
    edit = card_event("e1", "edit", "s1", 11, ts="2026-11-15T02:00:01.000Z",
                      fields={"question": "Edited *question*", "answer": "better"})
    resp = client.post("/api/events", json={"events": [decision("d1", "s1"), edit]})
    assert resp.json()["accepted"] == ["d1", "e1"]
    cards = {c["id"]: c for c in client.get("/api/queue", params={"today": "2026-11-15", "all": "true"}).json()["cards"]}
    assert "<em>question</em>" in cards["s1"]["question_html"] and "better" in cards["s1"]["answer_html"]


def test_card_context_from_sidecar_and_inline(client, store):
    (store / "card_context.json").write_text(json.dumps({"version": 1, "cards": {
        "c1": {"explanation": "Rotations make q·k depend on **offset**.", "source_excerpt": "RoPE rotates q and k."},
        "c2": {"explanation": "B because.", "option_rationales": ["A is *wrong*", "B is right"]},
        "c3": {"explanation": "ignored", "option_rationales": ["x", "y"]},  # TF: no per-option rationales
    }}))
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": [
        {"id": "s9", "type": "multiple_choice", "question": "Q", "answer": "Y", "options": ["X", "Y"],
         "correct_answer": "Y", "explanation": "inline wins", "option_rationales": ["no", "yes"],
         "source_excerpt": "Y is it.", "source_note": "n.md"},
        {"id": "s8", "type": "true_false", "question": "T?", "answer": "False", "correct_answer": "False"},
    ]}))
    cards = {c["id"]: c for c in client.get("/api/queue", params={"today": "2026-12-01", "all": "true"}).json()["cards"]}
    assert "<strong>offset</strong>" in cards["c1"]["explanation_html"]
    assert "RoPE rotates" in cards["c1"]["excerpt_html"]
    assert cards["c2"]["rationales_html"] == ["A is <em>wrong</em>", "B is right"]
    assert "rationales_html" not in cards["c3"]

    staged = {c["id"]: c for c in client.get("/api/staged").json()["cards"]}
    assert "inline wins" in staged["s9"]["explanation_html"] and staged["s9"]["rationales_html"] == ["no", "yes"]
    assert staged["s8"]["correct_value"] is False and "explanation_html" not in staged["s8"]
    assert staged["s9"]["question"] == "Q" and staged["s9"]["answer"] == "Y"
    assert staged["s9"]["explanation"] == "inline wins" and staged["s9"]["option_rationales"] == ["no", "yes"]
    assert staged["s9"]["source_excerpt"] == "Y is it." and staged["s8"]["explanation"] == ""


def test_corrupt_card_context_does_not_block_reviews(client, store):
    (store / "card_context.json").write_text('{"version": 1, "cards": {')
    body = client.get("/api/queue", params={"today": "2026-11-15"}).json()
    assert [c["id"] for c in body["cards"]] == ["c1", "c3"]


def test_math_survives_markdown():
    from review_app.api import _md
    out = _md.render("$$\n\\text{FLOPs} = 6 \\times \\text{\\# Params}\n$$\n\nand $a_1 < b_2$ is **bold**")
    assert "\\text{\\# Params}" in out and "$a_1 &lt; b_2$" in out and "<strong>bold</strong>" in out
    assert _md.renderInline("costs $5 and $10 *here*") == "costs $5 and $10 <em>here</em>"


def card_event(id, typ, card_id, seq, ts="2026-11-15T02:00:00.000Z", **extra):
    return {"v": 1, "id": id, "type": typ, "card_id": card_id, "ts": ts, "day": "2026-11-15",
            "device": "phone", "seq": seq, **extra}


def test_cards_endpoint_has_raw_fields_schedule_and_history(client):
    client.post("/api/events", json={"events": [event("r1", card="c1", quality=1), event("r2", card="c3", quality=2, seq=2)]})
    cards = {c["id"]: c for c in client.get("/api/cards", params={"today": "2026-11-15"}).json()["cards"]}
    c1 = cards["c1"]
    assert c1["question"] == "What is **RoPE**?" and "<strong>" in c1["question_html"]
    assert [h["quality"] for h in c1["history"]] == [1] and c1["lapses"] == 1
    assert cards["c3"]["lapses"] == 0  # Hard is a pass under FSRS
    assert c1["stability"] > 0 and 1 <= c1["difficulty"] <= 10 and c1["retrievability"] == 1.0
    assert cards["c2"]["stability"] is None and cards["c2"]["retrievability"] is None  # never reviewed
    assert c1["explanation"] == "" and c1["option_rationales"] == []
    assert cards["c2"]["is_due"] is False and cards["c1"]["is_due"] is True  # Again: due again today


def test_create_edit_delete_from_web(client):
    resp = client.post("/api/events", json={"events": [
        card_event("k1", "create", "w1", 20, card={"type": "mcq", "question": "New?", "choices": ["x", "y"], "correctIndex": 1}),
        card_event("k2", "edit", "c1", 21, fields={"question": "What is RoPE, really?"}),
        card_event("k3", "delete", "c3", 22),
        card_event("k4", "edit", "c2", 23, fields={"correctIndex": 5}),  # invalid result: ignored on apply
        card_event("k5", "edit", "c2", 24, fields={"bogus": 1}),  # invalid event: rejected at the door
    ]}).json()
    assert resp["accepted"] == ["k1", "k2", "k3", "k4"] and resp["rejected"] == ["k5"]
    cards = {c["id"]: c for c in client.get("/api/cards", params={"today": "2026-11-15"}).json()["cards"]}
    assert set(cards) == {"c1", "c2", "w1"}
    assert cards["w1"]["choices"] == ["x", "y"] and cards["w1"]["correct_index"] == 1
    assert cards["w1"]["source_note"] == "manual" and cards["w1"]["created_at"] == "2026-11-15T02:00:00.000Z"
    assert cards["c1"]["question"] == "What is RoPE, really?"
    assert cards["c2"]["correct_index"] == 1
    stats = client.get("/api/stats", params={"today": "2026-11-15"}).json()
    assert stats["total_cards"] == 3


def test_answer_edit_keeps_sidecar_explanation(client, store):
    (store / "card_context.json").write_text(json.dumps({"version": 1, "cards": {
        "c2": {"explanation": "B because.", "option_rationales": ["no", "yes"], "source_excerpt": "quote"}}}))
    client.post("/api/events", json={"events": [card_event("k1", "edit", "c2", 1, fields={"choices": ["A2", "B2"]})]})
    c2 = next(c for c in client.get("/api/cards", params={"today": "2026-12-01"}).json()["cards"] if c["id"] == "c2")
    assert c2["choices"] == ["A2", "B2"]
    assert c2["explanation"] == "B because." and c2["option_rationales"] == ["no", "yes"] and c2["source_excerpt"] == "quote"


def test_activity_history_and_forecast(client):
    client.post("/api/events", json={"events": [event("r1", card="c1", quality=4), event("r2", card="c3", quality=1, seq=2)]})
    body = client.get("/api/activity", params={"today": "2026-11-15", "days": 7, "ahead": 3}).json()
    assert body["history"][-1] == {"day": "2026-11-15", "reviewed": 2, "correct": 1}
    assert len(body["history"]) == 7
    assert [f["day"] for f in body["forecast"]] == ["2026-11-15", "2026-11-16", "2026-11-17"]
    assert body["forecast"][0]["due"] == 1  # c3 (failed) due again today
    assert body["forecast"][1]["due"] == 0
    assert body["forecast"][2]["due"] == 1  # c1: first Good -> 2 days


def test_spa_deep_links_serve_the_shell(client):
    page = client.get("/cards")
    assert page.status_code == 200 and '<div id="root">' in page.text
    assert client.get("/assets/nope.js").status_code == 404
    assert client.get("/api/nope").status_code == 404


def test_insights(client):
    # c1: Good, then forgotten 3 times (a leech); c3: Good then Good on time
    evs = [event("r1", card="c1", quality=4, seq=1, ts="2026-11-01T01:00:00.000Z")]
    for i, d in enumerate(("2026-11-03", "2026-11-04", "2026-11-05")):
        evs.append(event(f"a{i}", card="c1", quality=0, seq=10 + i, ts=f"{d}T01:00:00.000Z"))
    evs += [event("g1", card="c3", quality=4, seq=20, ts="2026-11-01T02:00:00.000Z"),
            event("g2", card="c3", quality=4, seq=21, ts="2026-11-03T02:00:00.000Z")]
    for e in evs:
        e["day"] = e["ts"][:10]
    assert len(client.post("/api/events", json={"events": evs}).json()["accepted"]) == len(evs)
    body = client.get("/api/insights", params={"today": "2026-11-06"}).json()
    s = body["summary"]
    assert s["cards"] == 3 and s["reviewed"] == 2 and s["reviews_30d"] == 6
    # retention excludes first reviews: c1 3 fails + c3 1 pass = 1/4
    assert s["actual_retention"] == 0.25 and s["retention_reviews"] == 4
    assert 0 < s["predicted_retention"] < 1 and s["target_retention"] == 0.9
    assert body["maturity"] == {"new": 1, "learning": 2, "mature": 0}
    assert sum(body["difficulty"]) == 2 and sum(b["cards"] for b in body["recall"]) == 2
    assert [l["id"] for l in body["leeches"]] == ["c1"] and body["leeches"][0]["lapses"] == 3
    assert body["leeches"][0]["last_forgotten"] == "2026-11-05"
    assert sum(t["cards"] for t in body["topics"]) == 3


def test_insights_empty_deck(client):
    body = client.get("/api/insights", params={"today": "2026-11-06"}).json()
    assert body["summary"]["predicted_retention"] is None and body["summary"]["actual_retention"] is None
    assert body["leeches"] == [] and body["maturity"]["new"] == 3


def test_star_is_an_edit_of_tags_and_filters_the_queue(client):
    star = {"v": 1, "id": "s1", "type": "edit", "card_id": "c2", "fields": {"tags": ["important"]},
            "ts": "2026-11-15T01:00:00.000Z", "day": "2026-11-15", "device": "phone", "seq": 1}
    assert client.post("/api/events", json={"events": [star]}).json()["accepted"] == ["s1"]
    body = client.get("/api/queue", params={"today": "2026-11-15", "all": "true", "important": "true"}).json()
    assert [c["id"] for c in body["cards"]] == ["c2"]
    assert body["cards"][0]["important"] is True and body["cards"][0]["tags"] == ["important"]
    # Due-only starred queue: c2 isn't due yet
    assert client.get("/api/queue", params={"today": "2026-11-15", "important": "true"}).json()["cards"] == []
    plain = client.get("/api/queue", params={"today": "2026-11-15"}).json()["cards"]
    assert all(c["important"] is False for c in plain)
