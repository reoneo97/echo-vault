import asyncio
import hashlib
import json
import logging
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import mlflow

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.templating import Jinja2Templates

from .config import settings
from .paths import data_dir
from .agents.explainer import ExplainRequest, ExplainResponse, explain_cards
from .agents.orchestrator import run_pipeline
from .agents.tutor import tutor_chat
from .deck import load_deck
from .jobs import JobRequest, _llm_semaphore as _semaphore, generate_with_retry, get_manager
from .notes import NoteError, list_notes
from .openrouter import agent_health_stream, FLASHCARD_PROMPT
from .schemas import (
    BatchGenerateRequest, BatchGenerateResponse, FileResultEntry,
    FeedbackRequest, FeedbackResponse,
    ReviewEventsRequest,
    TutorChatRequest, TutorChatResponse,
)

logger = logging.getLogger(__name__)

LOGS_DIR = data_dir()

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

router = APIRouter()

MAX_RETRIES = 2  # see jobs.generate_with_retry
MAX_CONCURRENT_LLM = 5  # jobs._llm_semaphore


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/config")
async def get_config():
    """Returns the current backend configuration for eval logging."""
    def _git_sha() -> str:
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
            ).decode().strip()
        except Exception:
            return "unknown"

    return {
        "model": settings.openrouter_model,
        "temperature": settings.temperature,
        "top_p": settings.top_p,
        "max_tokens": settings.max_tokens,
        "max_concurrent_llm": MAX_CONCURRENT_LLM,
        "max_retries": MAX_RETRIES,
        "prompt_text": FLASHCARD_PROMPT,
        "prompt_hash": hashlib.sha256(FLASHCARD_PROMPT.encode()).hexdigest()[:12],
        "git_sha": _git_sha(),
    }


@router.get("/agent-health")
def test_open_router():
    return StreamingResponse(agent_health_stream(), media_type="text/html")


@router.post("/generate-flashcards-batch", response_model=BatchGenerateResponse)
async def generate_flashcards_batch(req: BatchGenerateRequest):
    valid_files = [f for f in req.files if f.diff_content.strip()]
    if not valid_files:
        raise HTTPException(status_code=400, detail="all diffs are empty")

    # Per-file budgets set by plugin based on word count heuristic; default 5 if missing
    budgets = [f.max_cards if f.max_cards is not None else 5 for f in valid_files]

    logger.info(
        "Batch request: %d files, budgets=%s",
        len(valid_files), budgets,
    )

    # One session_id groups all notes in this batch for MLflow trace filtering.
    session_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    experiment = "echovault-cards-evals" if req.source == "eval" else "echovault-cards"
    mlflow.set_experiment(experiment)

    start = time.time()
    tasks = [
        generate_with_retry(
            lambda f=f, budget=budget: run_pipeline(
                diff_content=f.diff_content,
                source_note=f.path,
                max_cards=budget,
                images=f.images if f.images else None,
                tags=f.tags,
                vault_path=f.vault_path,
                session_id=session_id,
            ),
            path=f.path,
        )
        for f, budget in zip(valid_files, budgets)
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    elapsed = time.time() - start

    file_results: list[FileResultEntry] = []
    for f, result in zip(valid_files, results):
        if isinstance(result, Exception):
            logger.error("Generate failed for file=%s after %d retries: %s", f.path, MAX_RETRIES, result)
            file_results.append(FileResultEntry(source_note=f.path, cards=[], error=str(result)))
        else:
            file_results.append(FileResultEntry(source_note=f.path, cards=result))

    total_cards = sum(len(fr.cards) for fr in file_results)
    failures = sum(1 for fr in file_results if fr.error)

    logger.info("Batch done: %d cards in %.1fs across %d files (%d failures)", total_cards, elapsed, len(valid_files), failures)

    # Log batch request
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": settings.openrouter_model,
        "batch": True,
        "max_cards": req.max_cards,
        "files": [
            {
                "source_note": fr.source_note,
                "tags": f.tags,
                "diff_content": f.diff_content,
                "num_images": len(f.images),
                "cards": [c.model_dump() for c in fr.cards],
                "budget": budget,
            }
            for f, fr, budget in zip(valid_files, file_results, budgets)
        ],
        "total_cards": total_cards,
        "elapsed_seconds": round(elapsed, 2),
    }
    log_file = LOGS_DIR / "requests.jsonl"
    with open(log_file, "a") as fh:
        fh.write(json.dumps(log_entry) + "\n")

    return BatchGenerateResponse(file_results=file_results)


@router.post("/explain-cards", response_model=ExplainResponse)
async def explain_cards_endpoint(req: ExplainRequest):
    """Add explanation / option rationales / verified source excerpt to existing cards of one note.
    Stateless like generation: the caller (cli backfill-context) owns where the result is stored."""
    if not req.cards:
        return ExplainResponse(cards=[])
    async with _semaphore:
        try:
            return await explain_cards(req)
        except Exception as e:
            logger.exception("explain-cards failed for %s", req.source_note)
            raise HTTPException(status_code=502, detail=f"explain failed: {e}")


@router.post("/feedback", response_model=FeedbackResponse)
async def submit_feedback(req: FeedbackRequest):
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_entries": len(req.entries),
        "accepted": sum(1 for e in req.entries if e.decision == "accepted"),
        "rejected": sum(1 for e in req.entries if e.decision == "rejected"),
        "edited": sum(1 for e in req.entries if e.decision == "edited"),
        "entries": [e.model_dump() for e in req.entries],
    }
    log_file = LOGS_DIR / "feedback.jsonl"
    with open(log_file, "a") as f:
        f.write(json.dumps(log_entry) + "\n")

    logger.info(
        "Feedback received: %d entries (%d accepted, %d rejected, %d edited)",
        log_entry["total_entries"], log_entry["accepted"],
        log_entry["rejected"], log_entry["edited"],
    )
    return FeedbackResponse(status="ok", received=len(req.entries))


@router.post("/review-events")
async def submit_review_events(req: ReviewEventsRequest):
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "events": [e.model_dump() for e in req.events],
    }
    log_file = LOGS_DIR / "review-events.jsonl"
    with open(log_file, "a") as f:
        f.write(json.dumps(log_entry) + "\n")
    logger.info("Review events received: %d events", len(req.events))
    return {"status": "ok", "received": len(req.events)}


@router.get("/logs")
async def view_logs(request: Request, limit: int = Query(default=20, ge=1, le=200)):
    log_file = LOGS_DIR / "requests.jsonl"
    entries: list[dict] = []
    if log_file.exists():
        lines = log_file.read_text().strip().splitlines()
        for line in reversed(lines):
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(entries) >= limit:
                break

    return templates.TemplateResponse("logs.html", {
        "request": request,
        "entries": entries,
    })


@router.get("/feedback-logs")
async def view_feedback_logs(request: Request, limit: int = Query(default=20, ge=1, le=200)):
    log_file = LOGS_DIR / "feedback.jsonl"
    entries: list[dict] = []
    if log_file.exists():
        lines = log_file.read_text().strip().splitlines()
        for line in reversed(lines):
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(entries) >= limit:
                break

    return templates.TemplateResponse("feedback-logs.html", {
        "request": request,
        "entries": entries,
    })


@router.post("/tutor/chat", response_model=TutorChatResponse)
async def tutor_chat_endpoint(req: TutorChatRequest):
    """One turn of a Socratic tutor conversation.

    Send `session_id` (client-generated, e.g. a timestamp) and the full
    `history` on every call — the tutor is stateless server-side. History is
    a list of {role, content} objects in chronological order.
    """
    history = [{"role": m.role, "content": m.content} for m in req.history]
    try:
        output = await tutor_chat(
            message=req.message,
            session_id=req.session_id,
            history=history,
            focus=req.focus,
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("tutor chat failed")
        raise HTTPException(status_code=502, detail=f"tutor failed: {e}")
    deck = await asyncio.to_thread(load_deck)
    cards = []
    for cid in output.cards_referenced:
        c = deck.card(cid)
        if c:
            cards.append({"id": cid, "question": c.get("question", ""), "source": c.get("sourceNotePath", "")})
    return TutorChatResponse(
        session_id=req.session_id,
        reply=output.reply,
        cards_referenced=[c["id"] for c in cards],
        assessment=output.assessment,
        topic=output.topic,
        cards=cards,
    )


@router.get("/tutor/topics")
async def tutor_topics():
    """Topics for the web tutor's focus picker (same grouping the tutor's list_topics tool uses)."""
    from .agents.tutor import topic_of
    deck = await asyncio.to_thread(load_deck)
    groups: dict[str, list[float]] = {}
    for c in deck.cards:
        groups.setdefault(topic_of(c), []).append(deck.schedules[c["id"]].easiness_factor)
    topics = [{"topic": t, "cards": len(v), "avg_easiness": round(sum(v) / len(v), 2)} for t, v in groups.items()]
    return {"topics": sorted(topics, key=lambda t: t["topic"])}


# ── Notes & jobs (server-side generation) ─────────────────────────────────────

@router.get("/notes")
async def notes_index():
    """In-scope notes on the server with whether they have content cards haven't been made from."""
    try:
        notes = await asyncio.to_thread(list_notes)
    except NoteError as e:
        raise HTTPException(status_code=503, detail=str(e))
    notes.sort(key=lambda n: n.modified, reverse=True)
    return {"notes": [n.__dict__ for n in notes],
            "pending": sum(n.status != "processed" for n in notes)}


@router.post("/jobs", status_code=202)
async def create_job(req: JobRequest):
    job = get_manager().submit(req)
    return job.view()


@router.get("/jobs")
async def list_jobs(limit: int = Query(20, ge=1, le=50)):
    from .schedule import status as schedule_status
    mgr = get_manager()
    return {"jobs": [j.view(full=False) for j in mgr.list(limit)], "schedule": schedule_status()}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = get_manager().jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such job")
    return job.view()


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    job = get_manager().cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such job")
    return job.view()


@router.get("/")
async def root():
    return {"response": "Hello World"}