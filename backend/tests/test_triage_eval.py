"""Triage-agreement eval: dataset build from archive + review logs, label mapping, scoring."""
import json

from app import triage_eval as te


def _write(tmp_path):
    store, vault = tmp_path / "store", tmp_path / "vault"
    (store / "reviews").mkdir(parents=True)
    (vault / "n").mkdir(parents=True)
    (vault / "n" / "a.md").write_text("note a")
    item = lambda i: {"id": i, "type": "standard", "question": f"Q{i}?", "answer": "A", "source_note": "n/a.md"}
    arch = [
        {"card_id": "c1", "decision": "accept", "decision_event_id": "e1", "item": item("c1")},
        {"card_id": "c2", "decision": "reject", "decision_event_id": "e2", "item": item("c2")},
        {"card_id": "c3", "decision": "accept", "decision_event_id": "e3", "item": item("c3")},
        {"card_id": "c4", "decision": "reject", "decision_event_id": "e4", "item": item("c4")},
    ]
    (store / "staged_archive.jsonl").write_text("".join(json.dumps(r) + "\n" for r in arch))
    ev = [
        {"id": "e1", "type": "accept", "card_id": "c1", "ts": "1"},
        {"id": "e2", "type": "reject", "card_id": "c2", "ts": "2", "reasons": ["too-easy"]},
        {"id": "e3", "type": "accept", "card_id": "c3", "ts": "3"},
        {"id": "x3", "type": "edit", "card_id": "c3", "ts": "4", "fields": {"answer": "B"}},
        {"id": "e4", "type": "reject", "card_id": "c4", "ts": "5", "comment": te.NOTE_LEVEL_COMMENT},
    ]
    (store / "reviews" / "phone.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev) + "not json\n")
    return store, vault


def test_build_rows_and_labels(tmp_path):
    rows = {r["card_id"]: r for r in te.build_rows(*_write(tmp_path))}
    assert [te.human_label(rows[c]) for c in ("c1", "c2", "c3", "c4")] == ["good", "bad", "flawed", None]
    assert rows["c2"]["reasons"] == ["too-easy"]
    assert rows["c3"]["edit_fields"] == {"answer": "B"}
    assert rows["c1"]["note_sha_at_build"]


def test_score():
    pairs = [("bad", "bad", ["vague"]), ("bad", "good", ["too-easy"]), ("good", "good", []),
             ("good", "bad", []), ("flawed", "flawed", [])]
    s = te.score(pairs)
    assert s["n"] == 5 and s["agreement"] == 0.6
    assert s["reject_precision"] == 0.5 and s["reject_recall"] == 0.5
    assert s["flag_recall"] == 2 / 3  # bad+flawed flagged: the vague one and the flawed one
    assert s["recall_by_reason"] == {"vague": 1.0, "too-easy": 0.0}
    assert s["confusion"]["flawed"]["flawed"] == 1
    assert s["always_accept_agreement"] == 0.6
