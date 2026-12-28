"""Background jobs on the server: card generation and context backfill.

Every client (web UI, Obsidian plugin, CLI, MCP) starts work here and polls for progress; no device
calls an LLM itself. Jobs run one at a time (in creation order); inside a job up to
`job_concurrency` notes run in parallel. Generated cards are appended to staged_queue.json as each
note finishes, so triage can start before the job ends. History of recent jobs survives restarts.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .config import settings
from .notes import (NoteError, frontmatter_tags, resolve_images, resolve_note, vault_root)
from . import experiments, recap
from .experiments import ArmSpec
from .paths import data_dir

logger = logging.getLogger(__name__)

MAX_NOTES_PER_JOB = 50
MAX_RETRIES = 2
RETRY_BASE_DELAY = 0.5
KEEP_JOBS = 50
POLL_SYNC_SECONDS = 2.0

JobKind = Literal["generate", "backfill-context", "compare", "insight"]
ACTIVE_STATUSES = ("queued", "running")
JobSource = Literal["web", "plugin", "cli", "mcp", "background", "schedule"]

_llm_semaphore = asyncio.Semaphore(5)  # shared with the stateless /generate-flashcards-batch route


async def generate_with_retry(f, path: str):
    async with _llm_semaphore:
        last_exc: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                return await f()
            except Exception as e:  # noqa: BLE001 — provider errors are varied; retry all
                last_exc = e
                if attempt < MAX_RETRIES:
                    delay = RETRY_BASE_DELAY * (2 ** attempt)
                    logger.warning("Retrying %s (attempt %d/%d) after %.1fs: %s", path, attempt + 1, MAX_RETRIES, delay, e)
                    await asyncio.sleep(delay)
        raise last_exc  # type: ignore[misc]


# ── Request / state ───────────────────────────────────────────────────────────

class JobRequest(BaseModel):
    kind: JobKind = "generate"
    source: JobSource = "web"
    # generate: explicit notes, or every note with unprocessed content
    paths: list[str] = Field(default_factory=list, max_length=MAX_NOTES_PER_JOB)
    all_pending: bool = False
    # skip notes edited in the last N minutes (all_pending only) so a note mid-edit isn't read
    min_idle_minutes: int = Field(0, ge=0, le=24 * 60)
    limit: int = Field(10, ge=1, le=MAX_NOTES_PER_JOB)
    force: bool = False  # generate from the whole note, not only what changed since the last run
    max_cards: int | None = Field(None, ge=1, le=20)
    # path -> sha256 of the content the caller saw; the job waits until Syncthing delivers it
    expect: dict[str, str] = Field(default_factory=dict)
    # compare: the two variants to run side by side on `paths` (see comparisons.py)
    arms: list[ArmSpec] = Field(default_factory=list, max_length=2)
    name: str = Field("", max_length=120)

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "generate" and not self.paths and not self.all_pending:
            raise ValueError("give `paths` or set `all_pending`")
        if self.kind == "compare":
            from .comparisons import MAX_COMPARE_NOTES
            if len(self.arms) != 2:
                raise ValueError("a comparison needs exactly two arms")
            if not 1 <= len(self.paths) <= MAX_COMPARE_NOTES:
                raise ValueError(f"pick 1-{MAX_COMPARE_NOTES} notes to compare")
        for p in self.paths:
            resolve_note(p)  # raises NoteError (a ValueError) for unsafe paths
        return self


@dataclass
class NoteProgress:
    path: str
    status: str = "queued"  # queued | waiting | running | done | skipped | failed | cancelled
    cards: int = 0
    detail: str = ""


@dataclass
class Job:
    id: str
    kind: str
    source: str
    params: dict
    status: str = "queued"  # queued | running | done | failed | cancelled
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    notes: list[NoteProgress] = field(default_factory=list)
    total_cards: int = 0
    card_ids: list[str] = field(default_factory=list)
    error: str = ""
    cancel_requested: bool = False

    def view(self, full: bool = True) -> dict:
        d = asdict(self)
        d.pop("cancel_requested")
        counts: dict[str, int] = defaultdict(int)
        for n in self.notes:
            counts[n.status] += 1
        d["counts"] = dict(counts)
        if not full:
            d.pop("card_ids")
            d["notes"] = [asdict(n) for n in self.notes if n.status in ("running", "waiting", "failed")][:10]
        return d


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ── Registry ──────────────────────────────────────────────────────────────────

class JobManager:
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "jobs.json"
        self.jobs: dict[str, Job] = {}
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return
        for d in raw.get("jobs", []):
            notes = [NoteProgress(**n) for n in d.pop("notes", [])]
            d.pop("counts", None)
            job = Job(**d, notes=notes)
            if job.status in ("queued", "running"):  # the server restarted under it
                job.status, job.error, job.finished_at = "failed", "server restarted", _now()
                for n in job.notes:
                    if n.status in ("queued", "waiting", "running"):
                        n.status = "cancelled"
            self.jobs[job.id] = job

    def save(self) -> None:
        recent = sorted(self.jobs.values(), key=lambda j: j.created_at)[-KEEP_JOBS:]
        self.jobs = {j.id: j for j in recent}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"jobs": [j.view() for j in recent]}, indent=1))
        os.replace(tmp, self.path)

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()

    def submit(self, req: JobRequest, start: bool = True) -> Job:
        """Register a job; with start=False the caller sets up its files first, then calls enqueue()."""
        job = Job(id=uuid.uuid4().hex[:12], kind=req.kind, source=req.source,
                  params=req.model_dump(), created_at=_now(),
                  notes=[NoteProgress(p) for p in req.paths])
        self.jobs[job.id] = job
        self.save()
        if start:
            self.enqueue(job)
        return job

    def enqueue(self, job: Job) -> None:
        self.queue.put_nowait(job.id)
        self.start()

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job and job.status in ("queued", "running"):
            job.cancel_requested = True
            if job.status == "queued":
                job.status, job.finished_at = "cancelled", _now()
                for n in job.notes:
                    n.status = "cancelled"
            self.save()
        return job

    def list(self, limit: int = 20) -> list[Job]:
        return sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)[:limit]

    def active(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.status == "running"), None)

    async def _run_forever(self) -> None:
        while True:
            job_id = await self.queue.get()
            job = self.jobs.get(job_id)
            if job is None or job.status != "queued":
                continue
            job.status, job.started_at = "running", _now()
            self.save()
            try:
                if job.kind == "generate":
                    await run_generate(job, self)
                elif job.kind == "compare":
                    from .comparisons import run_compare
                    await run_compare(job, self)
                elif job.kind == "insight":
                    await run_insight(job, self)
                else:
                    await run_backfill(job, self)
                job.status = "cancelled" if job.cancel_requested else "done"
            except Exception as e:  # noqa: BLE001
                logger.exception("job %s failed", job.id)
                job.status, job.error = "failed", str(e) or type(e).__name__
            job.finished_at = _now()
            self.save()
            await asyncio.to_thread(_compact_quietly)


def _compact_quietly() -> None:
    from .staged_compact import compact
    from .tools.card_store import _store_path
    try:
        compact(_store_path())
    except Exception:  # noqa: BLE001 — never let cleanup take a job down
        logger.exception("staged queue compaction failed")


# ── Generate ──────────────────────────────────────────────────────────────────

async def _wait_for_content(path: Path, expected: str, job: Job) -> str | None:
    """Content of `path` once its sha256 matches `expected` (Syncthing may still be delivering it)."""
    deadline = time.monotonic() + settings.job_sync_wait_seconds
    while True:
        try:
            raw = path.read_bytes()  # the plugin hashes raw bytes, so CRLF notes must too
            if hashlib.sha256(raw).hexdigest() == expected:
                # Same newline handling as Path.read_text() on the non-waiting path.
                return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        except FileNotFoundError:
            pass
        if time.monotonic() > deadline or job.cancel_requested:
            return None
        await asyncio.sleep(POLL_SYNC_SECONDS)


async def run_generate(job: Job, mgr: JobManager) -> None:
    from .agents.orchestrator import run_pipeline
    from .staged_queue import append_staged
    from .tools import vault_scan
    from .tools.card_store import compute_diff, record_processed

    p = JobRequest.model_validate(job.params)
    root = vault_root()
    if p.all_pending:
        pending = await asyncio.to_thread(
            vault_scan.idle_pending, root, settings.echovault_scope,
            exclude_paths=settings.echovault_exclude_paths, min_idle_minutes=p.min_idle_minutes)
        job.notes = [NoteProgress(n.path) for n in pending[:p.limit]]
        mgr.save()
    max_cards = p.max_cards or settings.job_default_max_cards
    sem = asyncio.Semaphore(settings.job_concurrency)
    lock = asyncio.Lock()
    live, variants = await _live_variants()

    async def one(note: NoteProgress) -> None:
        async with sem:
            if job.cancel_requested:
                note.status = "cancelled"
                return
            path = resolve_note(note.path)
            expected = p.expect.get(note.path)
            if expected:
                note.status = "waiting"
                content = await _wait_for_content(path, expected, job)
                if content is None:
                    note.status, note.detail = "failed", "the latest version hasn't reached the server yet (Syncthing)"
                    return
            elif not path.is_file():
                note.status, note.detail = "failed", "note not found on the server"
                return
            else:
                content = path.read_text(encoding="utf-8", errors="replace")
            if recap.is_recap(content):
                await _run_recap(note, content, p, job, mgr, root, lock)
                return
            diff = content if p.force else compute_diff(note.path, content)
            if not diff.strip():
                note.status, note.detail = "skipped", "no new content since cards were last made"
                return
            note.status = "running"
            images = resolve_images(content, path)
            tags = frontmatter_tags(content)
            arm = experiments.assign_arm(live["id"], job.id, note.path) if live else None
            meta: dict = {}
            try:
                cards = await generate_with_retry(lambda: run_pipeline(
                    diff_content=diff, source_note=note.path, max_cards=max_cards,
                    images=images or None, tags=tags, vault_path=str(root), session_id=job.id,
                    variant=variants[arm] if arm else None, meta=meta,
                ), note.path)
            except Exception as e:  # noqa: BLE001
                logger.error("generate failed for %s: %s", note.path, e)
                note.status, note.detail = "failed", str(e)[:300] or type(e).__name__
                return
            dumped = [{**c.model_dump(), "source_note": note.path} for c in cards]
            tag = None
            if arm:
                # Blind A/B tag: triage never shows it; it rides into staged_archive.jsonl with the item
                tag = {"experiment": live["id"], "arm": arm, **variants[arm].info(), "model_used": meta.get("model_used", "")}
                for d in dumped:
                    d["variant"] = tag
                await asyncio.to_thread(experiments.record_note, live["id"], arm, len(dumped))
            async with lock:
                staged = await asyncio.to_thread(append_staged, dumped, generated_by=job.source, session_id=job.id) if dumped else []
                await asyncio.to_thread(record_processed, note.path, content)
                job.card_ids.extend(s["id"] for s in staged)
                job.total_cards += len(staged)
                _log_request(note.path, tags, diff, len(images), dumped, max_cards, job, tag)
            note.status, note.cards = "done", len(staged)
            mgr.save()
            note.cards += await _paper_insight(note.path, content, job, lock)
            mgr.save()

    import mlflow
    mlflow.set_experiment("echovault-cards")
    await asyncio.gather(*(one(n) for n in job.notes))
    if job.notes and all(n.status == "failed" for n in job.notes):
        job.error = job.notes[0].detail


async def _paper_insight(path: str, content: str, job: Job, lock: asyncio.Lock) -> int:
    """Stage a key-insight card for a paper note unless one exists (agents/insight.py). Outside any
    live A/B arm: the cards carry no variant tag. Returns the number of cards staged."""
    from .agents.insight import insight_cards, is_paper
    from .coverage import covered_cards
    from .staged_queue import append_staged

    if not settings.paper_insight or not is_paper(content):
        return 0
    meta: dict = {}
    try:
        covered = await asyncio.to_thread(covered_cards, path, str(vault_root()))
        cards = await generate_with_retry(lambda: insight_cards(content, path, covered, session_id=job.id, meta=meta), path)
    except Exception as e:  # noqa: BLE001 — the regular cards are already staged
        logger.warning("paper insight failed for %s: %s", path, e)
        return 0
    if not cards:
        return 0
    dumped = [{**c.model_dump(), "source_note": path, "insight": True} for c in cards]
    async with lock:
        staged = await asyncio.to_thread(append_staged, dumped, generated_by=job.source, session_id=job.id)
        job.card_ids.extend(s["id"] for s in staged)
        job.total_cards += len(staged)
        _log_request(f"{path}#insight", [], "", 0, dumped, len(dumped), job, None)
    return len(staged)


async def run_insight(job: Job, mgr: "JobManager") -> None:
    """Key-insight cards only, for the given paper notes (or every `type: paper` note in scope)."""
    from .agents.insight import is_paper
    from .tools import vault_scan

    p = JobRequest.model_validate(job.params)
    root = vault_root()
    if not job.notes:
        paths = p.paths or [rel for rel, abs_ in vault_scan.iter_notes(root, settings.echovault_scope,
                                                                         exclude_paths=settings.echovault_exclude_paths)
                            if is_paper(abs_.read_text(encoding="utf-8", errors="replace"))]
        job.notes = [NoteProgress(x) for x in paths[:MAX_NOTES_PER_JOB]]
        mgr.save()
    sem = asyncio.Semaphore(settings.job_concurrency)
    lock = asyncio.Lock()

    async def one(note: NoteProgress) -> None:
        async with sem:
            if job.cancel_requested:
                note.status = "cancelled"
                return
            path = resolve_note(note.path)
            if not path.is_file():
                note.status, note.detail = "failed", "note not found on the server"
                return
            content = path.read_text(encoding="utf-8", errors="replace")
            if not is_paper(content):
                note.status, note.detail = "skipped", "not a paper note (frontmatter type: paper)"
                return
            note.status = "running"
            note.cards = await _paper_insight(note.path, content, job, lock)
            note.status = "done"
            note.detail = "" if note.cards else "key insight already covered (or the critic rejected the card)"
            mgr.save()

    await asyncio.gather(*(one(n) for n in job.notes))


async def _run_recap(note: NoteProgress, content: str, p: "JobRequest", job: Job, mgr: "JobManager",
                     root: Path, lock: asyncio.Lock) -> None:
    """A chat recap: one generation per new entry, budgeted by its verdict (see recap.py)."""
    from .agents.generator import Variant
    from .agents.orchestrator import run_pipeline
    from .coverage import covered_cards
    from .staged_queue import append_staged
    from .tools import card_store

    store = card_store._store_path()
    entry = card_store._load_manifest(store).get(note.path) or {}
    entries = recap.split_entries(content)
    todo = recap.new_entries(entries, None if p.force else entry.get("recap_entries"))
    todo = [e for e in todo if e.budget > 0] + [e for e in todo if e.budget == 0]
    if not any(e.budget for e in todo):
        if todo:  # only speculative entries are new: remember them so they aren't re-checked
            async with lock:
                await asyncio.to_thread(_record_recap, note.path, content, todo)
        note.status, note.detail = "skipped", "no new recap entries since cards were last made"
        return
    note.status = "running"
    text, version = await asyncio.to_thread(recap.load_recap_prompt)
    variant = Variant(f"{recap.RECAP_PROMPT_NAME}@production", version, text, settings.openrouter_model)
    routes = await recap.route([e for e in todo if e.budget], root, note.path)
    tags = frontmatter_tags(content)
    sem = asyncio.Semaphore(settings.job_concurrency)
    done, failed, total = [], 0, 0

    async def one_entry(e: "recap.Entry") -> None:
        nonlocal failed, total
        if e.budget == 0 or job.cancel_requested:
            if e.budget == 0:
                done.append(e)
            return
        async with sem:
            related = routes.get(e.key, [])
            extra = []
            for path, _ in related:
                extra += covered_cards(path, str(root))
            try:
                cards = await generate_with_retry(lambda: run_pipeline(
                    diff_content=recap.entry_source(e), source_note=note.path, max_cards=e.budget,
                    tags=tags, source_content=e.text, vault_path=str(root), session_id=job.id,
                    variant=variant, extra_covered=extra[:60],
                    learner_take=e.take if e.verdict in ("corrected", "refined") else "",
                ), f"{note.path}#{e.key}")
            except Exception as ex:  # noqa: BLE001 — other entries go on; this one is retried next run
                logger.error("recap entry %s (%s) failed: %s", e.key, e.question[:60], ex)
                failed += 1
                return
            dumped = [{**c.model_dump(), "source_note": note.path, "origin": recap.origin(e, related)} for c in cards]
            async with lock:
                staged = await asyncio.to_thread(append_staged, dumped, generated_by=job.source, session_id=job.id) if dumped else []
                job.card_ids.extend(s["id"] for s in staged)
                job.total_cards += len(staged)
                total += len(staged)
                note.cards = total
                _log_request(f"{note.path}#{e.key}", tags, e.text, 0, dumped, e.budget, job, None)
            done.append(e)
            mgr.save()

    await asyncio.gather(*(one_entry(e) for e in todo))
    async with lock:  # the same lock guards every manifest write in this job
        await asyncio.to_thread(_record_recap, note.path, content, done)
    n = sum(1 for e in todo if e.budget)
    note.status = "failed" if failed and failed == n else "done"
    note.detail = f"chat recap: {n - failed}/{n} entries carded" + (f", {failed} failed (retried next run)" if failed else "")
    mgr.save()


def _record_recap(path: str, content: str, done: list) -> None:
    """Manifest entry for a recap: content plus which entries (key -> text hash) are carded."""
    from .tools import card_store
    store = card_store._store_path()
    manifest = card_store._load_manifest(store)
    old = (manifest.get(path) or {}).get("recap_entries") or {}
    old.update({e.key: recap.text_hash(e) for e in done})
    manifest[path] = {"content": content, "processed_at": _now(), "recap_entries": old}
    card_store._save_manifest(store, manifest)


async def _live_variants() -> tuple[dict | None, dict]:
    """The running live experiment and its arms' Variants, or (None, {}). Generation goes on
    without the experiment if its prompts can't be fetched."""
    live = await asyncio.to_thread(experiments.current)
    if not live:
        return None, {}
    try:
        variants = {a: await asyncio.to_thread(experiments.variant, cfg) for a, cfg in live["arms"].items()}
        return live, variants
    except Exception as e:  # noqa: BLE001
        logger.warning("live experiment %s skipped for this job: %s", live["id"], e)
        return None, {}


def _log_request(path: str, tags, diff: str, n_images: int, cards: list[dict], budget: int, job: Job,
                 variant: dict | None = None) -> None:
    """Same requests.jsonl shape as the batch route — the eval pipeline reads it."""
    entry = {
        "timestamp": _now(), "model": variant["model"] if variant else settings.openrouter_model,
        "variant": variant, "batch": True, "job_id": job.id,
        "source": job.source, "max_cards": budget,
        "files": [{"source_note": path, "tags": tags, "diff_content": diff, "num_images": n_images,
                   "cards": cards, "budget": budget}],
        "total_cards": len(cards),
    }
    with (data_dir() / "requests.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


# ── Backfill context ──────────────────────────────────────────────────────────

def backfill_todo() -> tuple[dict[str, list[dict]], dict]:
    """Cards (deck + staged) without explanation or sidecar context, grouped by source note."""
    from .card_context import load_context, source_of
    from .deck import read_json
    from .tools.card_store import _store_path

    store = _store_path()
    deck = read_json(store / "flashcards.json", {"cards": []}).get("cards", [])
    staged = read_json(store / "staged_queue.json", {"pending": []}).get("pending", [])
    context = load_context(store)
    todo: dict[str, list[dict]] = defaultdict(list)
    for card in deck + staged:
        if card.get("explanation") or card.get("id") in context:
            continue
        todo[source_of(card)].append(card)
    return todo, context


async def run_backfill(job: Job, mgr: JobManager) -> None:
    from .agents.explainer import ExplainRequest, explain_cards
    from .card_context import save_context, to_explain_input
    from .tools.card_store import _store_path

    p = JobRequest.model_validate(job.params)
    todo, context = await asyncio.to_thread(backfill_todo)
    job.notes = [NoteProgress(n) for n in sorted(todo)[:p.limit]]
    mgr.save()
    store = _store_path()
    for note in job.notes:
        if job.cancel_requested:
            note.status = "cancelled"
            continue
        try:
            path = resolve_note(note.path)
        except NoteError as e:
            note.status, note.detail = "skipped", str(e)
            continue
        if not path.is_file():
            note.status, note.detail = "skipped", "note not found on the server"
            continue
        note.status = "running"
        cards = todo[note.path]
        try:
            res = await generate_with_retry(lambda: explain_cards(ExplainRequest(
                source_note=note.path, note_content=path.read_text(encoding="utf-8", errors="replace"),
                cards=[to_explain_input(c) for c in cards])), note.path)
        except Exception as e:  # noqa: BLE001
            note.status, note.detail = "failed", str(e)[:300]
            continue
        now = _now()
        for c in res.cards:
            d = c.model_dump()
            context[d.pop("id")] = {**d, "generated_at": now, "model": settings.critic_model}
        await asyncio.to_thread(save_context, store, context)
        note.status, note.cards = "done", len(res.cards)
        note.detail = f"{len(res.cards)}/{len(cards)} cards"
        job.total_cards += len(res.cards)
        mgr.save()


manager: JobManager | None = None


def get_manager() -> JobManager:
    global manager
    if manager is None:
        manager = JobManager()
    return manager
