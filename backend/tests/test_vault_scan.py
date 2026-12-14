"""Tests for tools/vault_scan.py — manifest seeding and pending-note scan."""
import json

import pytest

from app.tools import card_store, vault_scan


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """A vault with an EchoVault/ store dir and a few notes."""
    root = tmp_path / "vault"
    store = root / "EchoVault"
    store.mkdir(parents=True)
    monkeypatch.setattr(card_store.settings, "echovault_store_path", str(store))
    monkeypatch.setattr(vault_scan, "MIN_WORDS", 0)  # placeholder notes; length rule tested in test_vault_scan_scope.py

    def write(rel, text="body"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    write("knowledge/ml/rope.md", "# RoPE")
    write("knowledge/ml/hnsw.md", "# HNSW")
    write("knowledge/ml/_index.md", "generated index")
    write("knowledge/career/exa.md", "# Exa")
    write("planning/tasks/x.md", "# a task")
    write("knowledge/ml/diagram.png", "not markdown")
    return root


def manifest(vault):
    return json.loads((vault / "EchoVault" / "manifest.json").read_text())


def test_seed_records_in_scope_notes_only(vault):
    report = vault_scan.seed_manifest(vault, scope=["knowledge"], exclude_paths=["knowledge/career"])
    m = manifest(vault)
    assert set(m) == {"knowledge/ml/rope.md", "knowledge/ml/hnsw.md"}
    assert report.seeded == 2
    assert m["knowledge/ml/rope.md"]["content"] == "# RoPE"
    assert m["knowledge/ml/rope.md"]["seeded"] is True


def test_seed_skips_underscore_files_and_non_markdown(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    m = manifest(vault)
    assert "knowledge/ml/_index.md" not in m
    assert "knowledge/ml/diagram.png" not in m


def test_seed_leaves_requested_notes_unseeded(vault):
    report = vault_scan.seed_manifest(vault, scope=["knowledge"], exclude_paths=["knowledge/career"],
                                      leave_unseeded=["knowledge/ml/hnsw.md"])
    assert set(manifest(vault)) == {"knowledge/ml/rope.md"}
    assert report.left_unseeded == ["knowledge/ml/hnsw.md"]


def test_seed_does_not_overwrite_existing_entries(vault):
    card_store.record_processed("knowledge/ml/rope.md", "older, already carded content")
    report = vault_scan.seed_manifest(vault, scope=["knowledge"], exclude_paths=["knowledge/career"])
    entry = manifest(vault)["knowledge/ml/rope.md"]
    assert entry["content"] == "older, already carded content"
    assert "seeded" not in entry
    assert report.already_tracked == 1


def test_seed_dry_run_writes_nothing(vault):
    report = vault_scan.seed_manifest(vault, scope=["knowledge"], dry_run=True)
    assert report.seeded == 2  # rope, hnsw (knowledge/career is excluded by default)
    assert not (vault / "EchoVault" / "manifest.json").exists()


def test_seed_is_idempotent(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    first = manifest(vault)
    report = vault_scan.seed_manifest(vault, scope=["knowledge"])
    assert report.seeded == 0
    assert manifest(vault) == first


def test_pending_lists_new_and_changed_notes(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"], exclude_paths=["knowledge/career"],
                             leave_unseeded=["knowledge/ml/hnsw.md"])
    (vault / "knowledge/ml/rope.md").write_text("# RoPE\nnew line")
    (vault / "knowledge/ml/fresh.md").write_text("# fresh")
    pending = {p.path: p.status for p in vault_scan.pending_notes(vault, scope=["knowledge"],
                                                                  exclude_paths=["knowledge/career"])}
    assert pending == {
        "knowledge/ml/hnsw.md": "new",
        "knowledge/ml/rope.md": "changed",
        "knowledge/ml/fresh.md": "new",
    }


def test_pending_empty_right_after_full_seed(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    assert vault_scan.pending_notes(vault, scope=["knowledge"]) == []


def test_changed_note_diff_uses_seeded_baseline(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    (vault / "knowledge/ml/rope.md").write_text("# RoPE\nrotary details")
    diff = card_store.compute_diff("knowledge/ml/rope.md", "# RoPE\nrotary details")
    assert diff == "rotary details"


def test_unseeded_note_diff_is_full_content(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"], leave_unseeded=["knowledge/ml/hnsw.md"])
    assert card_store.compute_diff("knowledge/ml/hnsw.md", "# HNSW") == "# HNSW"


def test_manifest_write_is_atomic(vault):
    vault_scan.seed_manifest(vault, scope=["knowledge"])
    assert not list((vault / "EchoVault").glob("*.tmp"))
