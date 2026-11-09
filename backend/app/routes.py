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
from .agents.orchestrator import run_pipeline
from .agents.tutor import tutor_chat
from .openrouter import agent_health_stream, FLASHCARD_PROMPT
from .schemas import (
    BatchGenerateRequest, BatchGenerateResponse, FileResultEntry,
    FeedbackRequest, FeedbackResponse,
    ReviewEventsRequest,
    StagedAcceptRequest, GradeReviewRequest,
    TutorChatRequest, TutorChatResponse,
)
from .staged_queue import append_staged_async, list_pending, accept_cards, reject_cards
from .tools.card_store import record_processed, _load_flashcards, _store_path, _save_flashcards
from .sm2 import sm2

logger = logging.getLogger(__name__)

LOGS_DIR = Path(__file__).parent.parent / "logs"
LOGS_DIR.mkdir(exist_ok=True)

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

router = APIRouter()

MAX_RETRIES = 2
RETRY_BASE_DELAY = 0.5  # seconds
MAX_CONCURRENT_LLM = 5  # max parallel LLM calls per batch request

_semaphore = asyncio.Semaphore(MAX_CONCURRENT_LLM)

async def generate_with_retry(f, path: str) -> list:
    async with _semaphore:
        last_exc: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                return await f()
            except Exception as e:
                last_exc = e
                if attempt < MAX_RETRIES:
                    delay = RETRY_BASE_DELAY * (2 ** attempt)
                    logger.warning("Retrying file=%s (attempt %d/%d) after %.1fs: %s", path, attempt + 1, MAX_RETRIES, delay, e)
                    await asyncio.sleep(delay)
        raise last_exc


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

    # Background/MCP sources: auto-stage cards and record manifest so next diff is incremental
    if req.source in ("background", "mcp"):
        all_cards = [
            {"type": c.type.value, "question": c.question, "answer": c.answer,
             "options": c.options, "correct_answer": c.correct_answer,
             "source_note": fr.source_note}
            for fr in file_results if not fr.error
            for c in fr.cards
        ]
        if all_cards:
            await append_staged_async(all_cards, generated_by=req.source, session_id=session_id)
        for f, fr in zip(valid_files, file_results):
            if not fr.error:
                try:
                    record_processed(f.path, f.full_content if f.full_content is not None else f.diff_content)
                except Exception as e:
                    logger.warning("record_processed failed for %s: %s", f.path, e)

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
    output = await tutor_chat(
        message=req.message,
        session_id=req.session_id,
        history=history,
    )
    return TutorChatResponse(
        session_id=req.session_id,
        reply=output.reply,
        cards_referenced=output.cards_referenced,
        assessment=output.assessment,
        topic=output.topic,
    )


@router.get("/staged")
async def get_staged():
    """List cards in the staged queue waiting for review."""
    pending = list_pending()
    return {"pending": pending, "count": len(pending)}


@router.post("/staged/accept")
async def accept_staged(req: StagedAcceptRequest):
    """Move accepted cards from staged queue into the live flashcard store."""
    count = accept_cards(req.card_ids)
    return {"accepted": count}


@router.post("/staged/reject")
async def reject_staged(req: StagedAcceptRequest):
    """Remove rejected cards from staged queue."""
    count = reject_cards(req.card_ids)
    return {"rejected": count}


@router.get("/reviews/due")
async def reviews_due(limit: int = Query(default=20, ge=1, le=200)):
    """List flashcards whose nextReviewDate is today or earlier."""
    from datetime import date
    today = date.today().isoformat()
    try:
        data = _load_flashcards(_store_path())
    except RuntimeError:
        return {"cards": [], "count": 0}
    due = [
        c for c in data.get("cards", [])
        if c.get("nextReviewDate", "9999-12-31") <= today
    ]
    due.sort(key=lambda c: c.get("nextReviewDate", ""))
    return {"cards": due[:limit], "count": len(due)}


@router.post("/reviews/grade")
async def grade_review(req: GradeReviewRequest):
    """Apply SM-2 update to a card in flashcards.json."""
    if not 0 <= req.quality <= 5:
        raise HTTPException(status_code=400, detail="quality must be 0-5")
    try:
        store = _store_path()
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    data = _load_flashcards(store)
    cards = data.get("cards", [])
    for i, card in enumerate(cards):
        if card.get("id") == req.card_id:
            result = sm2(
                quality=req.quality,
                repetitions=card.get("repetitions", 0),
                easiness_factor=card.get("easinessFactor", 2.5),
                interval=card.get("interval", 0),
            )
            cards[i] = {
                **card,
                "repetitions": result["repetitions"],
                "easinessFactor": result["easiness_factor"],
                "interval": result["interval"],
                "nextReviewDate": result["next_review_date"],
                "lastReviewedAt": datetime.now(timezone.utc).isoformat(),
            }
            data["cards"] = cards
            _save_flashcards(store, data)
            return {"card_id": req.card_id, "updated": result}
    raise HTTPException(status_code=404, detail=f"card {req.card_id!r} not found")


@router.get("/")
async def root():
    return {"response": "Hello World"}