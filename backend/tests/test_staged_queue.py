"""Tests for the staged queue module."""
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


def test_staged_file_is_atomic(tmp_path, monkeypatch):
    staged_queue.append_staged([SAMPLE_CARD], generated_by="background")
    store_path = card_store._store_path()
    # No .tmp file should remain
    assert not list(store_path.glob("*.tmp"))
