"""Read notes from the server's read-only copy of the vault (Syncthing: knowledge/, attachments/).

Ported from the plugin (plugin/src/core/generate.ts, utils.ts) so server-side generation sends the
same tags and embedded images the plugin used to.
"""
from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .config import settings
from .schemas import ImageData
from .tools import vault_scan

MAX_IMAGES = 5
MAX_IMAGE_SIZE = 5 * 1024 * 1024
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
               "bmp": "image/bmp", "webp": "image/webp"}
_EXT = "png|jpg|jpeg|gif|bmp|webp"
_WIKI_IMG = re.compile(rf"!\[\[([^\]|]+\.(?:{_EXT}))(?:\|[^\]]*)?\]\]", re.I)
_MD_IMG = re.compile(rf"!\[[^\]]*\]\(([^)]+\.(?:{_EXT}))\)", re.I)
_FM = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---")


class NoteError(ValueError):
    pass


def vault_root() -> Path:
    if not settings.echovault_vault_path:
        raise NoteError("ECHOVAULT_VAULT_PATH is not set on the server")
    return Path(settings.echovault_vault_path)


def resolve_note(rel: str) -> Path:
    """Absolute path of a vault-relative note; refuses anything outside the vault or not markdown."""
    root = vault_root().resolve()
    if not rel or rel.startswith("/") or "\\" in rel or not rel.endswith(".md"):
        raise NoteError(f"not a vault-relative markdown path: {rel!r}")
    path = (root / rel).resolve()
    if root not in path.parents:
        raise NoteError(f"path escapes the vault: {rel!r}")
    return path


def in_scope(rel: str) -> bool:
    scope = [s.rstrip("/") + "/" for s in settings.echovault_scope]
    excluded = [s.rstrip("/") + "/" for s in vault_scan.DEFAULT_EXCLUDE_PATHS + settings.echovault_exclude_paths]
    name = rel.rsplit("/", 1)[-1]
    return (any(rel.startswith(s) for s in scope) and not any(rel.startswith(x) for x in excluded)
            and not name.startswith("_"))


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frontmatter_tags(content: str) -> list[str]:
    m = _FM.match(content)
    if not m:
        return []
    fm = m.group(1)
    inline = re.search(r"^tags:\s*\[([^\]]*)\]", fm, re.M)
    if inline:
        return [t.strip().strip("\"'") for t in inline.group(1).split(",") if t.strip().strip("\"'")]
    block = re.search(r"^tags:\s*\n((?:[ \t]+-[ \t]+.+\n?)+)", fm, re.M)
    if block:
        return [re.sub(r"^[ \t]+-[ \t]+", "", t).strip() for t in re.findall(r"[ \t]+-[ \t]+.+", block.group(1))]
    single = re.search(r"^tags:\s*(\S+)", fm, re.M)
    if single and not single.group(1).startswith("["):
        return [single.group(1).strip()]
    return []


def image_refs(content: str) -> list[str]:
    refs: dict[str, None] = {}
    for rx in (_WIKI_IMG, _MD_IMG):
        for m in rx.finditer(content):
            refs[m.group(1).strip()] = None
    return list(refs)


@lru_cache(maxsize=1)
def _images_by_name(root: str, _stamp: int) -> dict[str, Path]:
    """basename -> first image found (Obsidian resolves ![[name.png]] by basename)."""
    found: dict[str, Path] = {}
    for p in sorted(Path(root).rglob("*")):
        if p.suffix.lower().lstrip(".") in MEDIA_TYPES and p.name not in found:
            found[p.name] = p
    return found


def resolve_images(content: str, note_path: Path) -> list[ImageData]:
    root = vault_root().resolve()
    by_name = None
    out: list[ImageData] = []
    for ref in image_refs(content)[:MAX_IMAGES]:
        candidates = [root / ref, note_path.parent / ref]
        path = next((c.resolve() for c in candidates if c.is_file()), None)
        if path is None:
            if by_name is None:
                # Refresh the index at most once a minute; images rarely move
                import time
                by_name = _images_by_name(str(root), int(time.time() // 60))
            path = by_name.get(ref.rsplit("/", 1)[-1])
        if path is None or root not in path.resolve().parents:
            continue
        try:
            if path.stat().st_size > MAX_IMAGE_SIZE:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        ext = path.suffix.lower().lstrip(".")
        out.append(ImageData(filename=path.relative_to(root).as_posix(), data=base64.b64encode(data).decode(),
                             media_type=MEDIA_TYPES.get(ext, "application/octet-stream")))
    return out


@dataclass
class NoteInfo:
    path: str
    status: str          # "new" | "changed" | "processed"
    modified: float      # mtime (seconds)
    words: int


def list_notes() -> list[NoteInfo]:
    """Every in-scope note that is card material, with whether it has unprocessed content."""
    from .tools.card_store import _load_manifest, _store_path

    root = vault_root()
    manifest = _load_manifest(_store_path())
    out = []
    for rel, path in vault_scan.iter_notes(root, settings.echovault_scope,
                                           exclude_paths=settings.echovault_exclude_paths):
        text = path.read_text(encoding="utf-8", errors="replace")
        entry = manifest.get(rel)
        status = "new" if entry is None else ("changed" if entry.get("content") != text else "processed")
        out.append(NoteInfo(rel, status, path.stat().st_mtime, len(text.split())))
    return out
