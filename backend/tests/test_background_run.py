"""Headless run: manifest-driven selection and incremental baselines."""
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.schemas import FlashcardPair
from app.tools import card_store, vault_scan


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


def manifest(vault):
    return json.loads((vault / "EchoVault" / "manifest.json").read_text())


@patch("app.routes.run_pipeline", new_callable=AsyncMock)
def test_background_run_keeps_full_content_as_baseline(mock_pipeline, client, vault):
    """After a background run on an edited note the baseline is the whole note,
    not just the added lines, so the next diff stays incremental."""
    mock_pipeline.return_value = [FlashcardPair(question="Q", answer="A")]
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    full = "# RoPE\nold line\nnew line"
    (vault / "knowledge/ml/rope.md").write_text(full)

    diff = card_store.compute_diff("knowledge/ml/rope.md", full)
    assert diff == "new line"
    resp = client.post("/generate-flashcards-batch", json={
        "source": "background",
        "files": [{"path": "knowledge/ml/rope.md", "diff_content": diff, "full_content": full}],
    })
    assert resp.status_code == 200
    assert manifest(vault)["knowledge/ml/rope.md"]["content"] == full
    assert card_store.compute_diff("knowledge/ml/rope.md", full) == ""


@patch("app.routes.run_pipeline", new_callable=AsyncMock)
def test_background_run_without_full_content_still_records_diff(mock_pipeline, client, vault):
    mock_pipeline.return_value = [FlashcardPair(question="Q", answer="A")]
    resp = client.post("/generate-flashcards-batch", json={
        "source": "background",
        "files": [{"path": "knowledge/ml/hnsw.md", "diff_content": "# HNSW"}],
    })
    assert resp.status_code == 200
    assert manifest(vault)["knowledge/ml/hnsw.md"]["content"] == "# HNSW"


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
    # hnsw.md was just written by the fixture (< 30 min ago) and is unseeded
    assert vault_scan.idle_pending(vault, ["knowledge"], exclude_paths=["knowledge/career"]) == []
