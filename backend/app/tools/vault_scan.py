"""Scan the vault for notes and keep the content manifest in step with them.

`seed_manifest` baselines existing notes (no LLM calls) so a headless run only
sees notes that are genuinely new or edited afterwards. `pending_notes` lists
what such a run would process.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import card_store


@dataclass
class SeedReport:
    seeded: int = 0
    already_tracked: int = 0
    left_unseeded: list[str] = field(default_factory=list)


@dataclass
class PendingNote:
    path: str
    status: str  # "new" | "changed"


def _norm(prefixes: list[str] | None) -> list[str]:
    return [p.rstrip("/") + "/" for p in (prefixes or [])]


def iter_notes(
    root: Path,
    scope: list[str],
    exclude_prefixes: tuple[str, ...] = ("_",),
    exclude_paths: list[str] | None = None,
) -> Iterator[tuple[str, Path]]:
    """Yield (vault-relative path, absolute path) for each in-scope markdown note."""
    root = Path(root)
    skipped = _norm(exclude_paths)
    for s in scope:
        base = root / s
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.md")):
            rel = p.relative_to(root).as_posix()
            if p.name.startswith(exclude_prefixes):
                continue
            if any(rel.startswith(x) for x in skipped):
                continue
            yield rel, p


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def seed_manifest(
    root: Path,
    scope: list[str],
    exclude_prefixes: tuple[str, ...] = ("_",),
    exclude_paths: list[str] | None = None,
    leave_unseeded: list[str] | None = None,
    dry_run: bool = False,
) -> SeedReport:
    """Record current content of in-scope notes as the baseline, without generating cards.

    Existing manifest entries are never overwritten (so re-running is safe), and
    anything in `leave_unseeded` stays out so it is picked up as a new note.
    """
    store = card_store._store_path()
    manifest = card_store._load_manifest(store)
    leave = set(leave_unseeded or [])
    report = SeedReport()
    now = datetime.now(timezone.utc).isoformat()

    for rel, path in iter_notes(root, scope, exclude_prefixes, exclude_paths):
        if rel in manifest:
            report.already_tracked += 1
        elif rel in leave:
            report.left_unseeded.append(rel)
        else:
            report.seeded += 1
            manifest[rel] = {"content": _read(path), "processed_at": now, "seeded": True}

    if not dry_run and report.seeded:
        card_store._save_manifest(store, manifest)
    return report


def pending_notes(
    root: Path,
    scope: list[str],
    exclude_prefixes: tuple[str, ...] = ("_",),
    exclude_paths: list[str] | None = None,
) -> list[PendingNote]:
    """Notes absent from the manifest ("new") or whose content differs from it ("changed")."""
    manifest = card_store._load_manifest(card_store._store_path())
    out: list[PendingNote] = []
    for rel, path in iter_notes(root, scope, exclude_prefixes, exclude_paths):
        entry = manifest.get(rel)
        if entry is None:
            out.append(PendingNote(rel, "new"))
        elif entry["content"] != _read(path):
            out.append(PendingNote(rel, "changed"))
    return out


def idle_pending(
    root: Path,
    scope: list[str],
    exclude_paths: list[str] | None = None,
    min_idle_minutes: int = 30,
    now: float | None = None,
) -> list[PendingNote]:
    """Pending notes that have not been touched for `min_idle_minutes`, so a
    headless run never reads a note mid-edit."""
    import time

    cutoff = (now if now is not None else time.time()) - min_idle_minutes * 60
    root = Path(root)
    return [
        n for n in pending_notes(root, scope, exclude_paths=exclude_paths)
        if (root / n.path).stat().st_mtime <= cutoff
    ]
