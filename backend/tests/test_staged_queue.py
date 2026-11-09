"""Tests for the staged queue module."""
import json

import pytest

from app.tools import card_store
from app import staged_queue


SAMPLE_CARD = {
    "type": "standard",
    "question": "What is RoPE?",
    "answer": "Rotary Position Embedding",
    "source_note": "knowledge/ml/rope.md",
}


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    store = tmp_path / "EchoVault"
    store.mkdir()
    monkeypatch.setattr(card_store.settings, "echovault_store_path", str(store))
    return store


def test_append_and_list_pending():
    staged_queue.append_staged([SAMPLE_CARD], generated_by="mcp", session_id="s1")
    pending = staged_queue.list_pending()
    assert len(pending) == 1
    card = pending[0]
    assert card["question"] == SAMPLE_CARD["question"]
    assert card["generated_by"] == "mcp"
    assert "id" in card
    assert "generated_at" in card


def test_append_multiple_accumulates():
    staged_queue.append_staged([SAMPLE_CARD], generated_by="background")
    staged_queue.append_staged([SAMPLE_CARD], generated_by="mcp")
    assert len(staged_queue.list_pending()) == 2


def test_accept_moves_to_live_store(tmp_path):
    # Seed flashcards.json
    store_path = card_store._store_path()
    (store_path / "flashcards.json").write_text(json.dumps({"version": 1, "cards": []}))

    staged_queue.append_staged([SAMPLE_CARD], generated_by="mcp")
    card_id = staged_queue.list_pending()[0]["id"]

    count = staged_queue.accept_cards([card_id])
    assert count == 1

    # Staged queue is now empty
    assert staged_queue.list_pending() == []

    # Card appears in flashcards.json
    live = card_store._load_flashcards(store_path)
    assert len(live["cards"]) == 1
    assert live["cards"][0]["question"] == SAMPLE_CARD["question"]
    # Staged metadata stripped
    assert "generated_by" not in live["cards"][0]
    assert "generated_at" not in live["cards"][0]


def test_reject_removes_from_queue():
    staged_queue.append_staged([SAMPLE_CARD], generated_by="mcp")
    card_id = staged_queue.list_pending()[0]["id"]

    count = staged_queue.reject_cards([card_id])
    assert count == 1
    assert staged_queue.list_pending() == []


def test_accept_unknown_id_is_noop():
    staged_queue.append_staged([SAMPLE_CARD], generated_by="mcp")
    count = staged_queue.accept_cards(["nonexistent-id"])
    assert count == 0
    assert len(staged_queue.list_pending()) == 1


def test_staged_file_is_atomic(tmp_path, monkeypatch):
    staged_queue.append_staged([SAMPLE_CARD], generated_by="background")
    store_path = card_store._store_path()
    # No .tmp file should remain
    assert not list(store_path.glob("*.tmp"))
