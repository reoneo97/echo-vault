"""Tests for the stateless backend + CLI-side state management.

Backend contract (new):
  - /generate-flashcards-batch returns cards and touches NO store files.

CLI contract:
  - After calling the route, the CLI writes staged_queue.json and
    updates manifest.json (record_processed) directly on the host.
  - Re-running a baselined note skips it (empty diff).
  - Rejecting cards removes them from staged_queue.json but leaves
    manifest.json untouched.
"""
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.schemas import FlashcardPair
from app.tools import card_store, vault_scan
from app.staged_queue import append_staged, list_pending, reject_cards, load_staged, _store_path as staged_store_path


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    store = root / "EchoVault"
    store.mkdir(parents=True)
    monkeypatch.setattr(card_store.settings, "echovault_store_path", str(store))
    for rel, text in {
        "knowledge/ml/rope.md": "# RoPE\nold line",
        "knowledge/ml/hnsw.md": "# HNSW",
        "knowledge/career/exa.md": "# Exa",
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def _manifest(vault):
    return json.loads((vault / "EchoVault" / "manifest.json").read_text())


def _staged(vault):
    return json.loads((vault / "EchoVault" / "staged_queue.json").read_text())


# ── Backend route: stateless ──────────────────────────────────────────────────

@patch("app.routes.run_pipeline", new_callable=AsyncMock)
def test_generate_route_does_not_touch_store(mock_pipeline, client, vault):
    """The backend route must return cards without writing any vault files."""
    mock_pipeline.return_value = [FlashcardPair(question="Q", answer="A")]
    store_dir = vault / "EchoVault"
    before = set(store_dir.iterdir())

    resp = client.post("/generate-flashcards-batch", json={
        "source": "background",
        "files": [{"path": "knowledge/ml/rope.md", "diff_content": "new line", "full_content": "# RoPE\nold line\nnew line"}],
    })
    assert resp.status_code == 200
    assert len(resp.json()["file_results"][0]["cards"]) == 1

    # Store directory must be unchanged
    assert set(store_dir.iterdir()) == before


@patch("app.routes.run_pipeline", new_callable=AsyncMock)
def test_generate_route_does_not_touch_store_mcp_source(mock_pipeline, client, vault):
    """source='mcp' must also leave store files alone."""
    mock_pipeline.return_value = [FlashcardPair(question="Q2", answer="A2")]
    store_dir = vault / "EchoVault"
    before = set(store_dir.iterdir())

    resp = client.post("/generate-flashcards-batch", json={
        "source": "mcp",
        "files": [{"path": "knowledge/ml/hnsw.md", "diff_content": "# HNSW"}],
    })
    assert resp.status_code == 200
    assert set(store_dir.iterdir()) == before


# ── CLI-side state: staged_queue + manifest ──────────────────────────────────

def test_cli_side_append_staged_and_record_processed(vault):
    """Simulates what cli.py does after a successful backend response."""
    full = "# RoPE\nold line\nnew line"
    cards = [{"type": "standard", "question": "Q", "answer": "A", "source_note": "knowledge/ml/rope.md"}]

    append_staged(cards, generated_by="background", session_id="20260101-120000")
    card_store.record_processed("knowledge/ml/rope.md", full)

    # staged_queue.json has the card
    pending = list_pending()
    assert len(pending) == 1
    assert pending[0]["question"] == "Q"
    assert pending[0]["source_note"] == "knowledge/ml/rope.md"

    # manifest baseline is the full content
    assert _manifest(vault)["knowledge/ml/rope.md"]["content"] == full

    # Next diff is empty — note would be skipped
    assert card_store.compute_diff("knowledge/ml/rope.md", full) == ""


def test_rerunning_baselined_note_produces_empty_diff(vault):
    """After record_processed, compute_diff returns '' for unchanged content."""
    content = "# HNSW\nsome text"
    card_store.record_processed("knowledge/ml/hnsw.md", content)
    assert card_store.compute_diff("knowledge/ml/hnsw.md", content) == ""


def test_reject_removes_cards_leaves_manifest(vault):
    """Rejecting staged cards removes them from staged_queue but not manifest."""
    full = "# HNSW\nsome text"
    cards = [{"type": "standard", "question": "Q", "answer": "A", "source_note": "knowledge/ml/hnsw.md"}]
    append_staged(cards, generated_by="background")
    card_store.record_processed("knowledge/ml/hnsw.md", full)

    ids = [c["id"] for c in list_pending()]
    removed = reject_cards(ids)
    assert removed == 1
    assert list_pending() == []

    # manifest untouched
    assert _manifest(vault)["knowledge/ml/hnsw.md"]["content"] == full


# ── vault_scan idle guard (unchanged) ────────────────────────────────────────

def test_idle_pending_uses_manifest_and_idle_guard(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"], exclude_paths=["knowledge/career"],
                             leave_unseeded=["knowledge/ml/hnsw.md"])
    old = time.time() - 3600
    for rel in ("knowledge/ml/rope.md", "knowledge/ml/hnsw.md", "knowledge/career/exa.md"):
        os.utime(vault / rel, (old, old))
    (vault / "knowledge/ml/rope.md").write_text("# RoPE\nold line\nedited")
    os.utime(vault / "knowledge/ml/rope.md", (old, old))

    picked = {n.path: n.status for n in vault_scan.idle_pending(vault, ["knowledge"], exclude_paths=["knowledge/career"])}
    assert picked == {"knowledge/ml/hnsw.md": "new", "knowledge/ml/rope.md": "changed"}


def test_idle_pending_skips_recently_edited(vault):
    assert vault_scan.idle_pending(vault, ["knowledge"], exclude_paths=["knowledge/career"]) == []
