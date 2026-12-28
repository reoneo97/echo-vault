"""Review app API. Reads the synced EchoVault/ folder; writes only reviews/<device>.jsonl
(reviews, undos and staged-card accept/reject decisions).

Run: ECHOVAULT_STORE_PATH=/srv/echovault/EchoVault uvicorn review_app.api:app --port 8000
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from markdown_it import MarkdownIt
from pydantic import BaseModel

from . import fsrs, insights
from .decisions import build_deck
from .events import parse_event, parse_lines, read_logs
from .replay import replay, surviving_reviews

DEVICE = os.getenv("ECHOVAULT_DEVICE", "phone")
MAX_FUTURE_SKEW = timedelta(minutes=2)

app = FastAPI(title="EchoVault review")
_markdown = MarkdownIt("commonmark", {"html": False})
# $$..$$ / $..$ spans go to KaTeX untouched: markdown would eat backslash escapes like \# and \_
_MATH = re.compile(r"\$\$.+?\$\$|(?<![\\$])\$(?!\s)[^$\n]+?(?<!\s)\$", re.S)


class _Md:
    @staticmethod
    def _protect(text: str) -> tuple[str, list[str]]:
        spans: list[str] = []

        def stash(m: re.Match) -> str:
            spans.append(m.group(0))
            return f"\ue000{len(spans) - 1}\ue001"
        return _MATH.sub(stash, text), spans

    @staticmethod
    def _restore(rendered: str, spans: list[str]) -> str:
        return re.sub("(\\d+)",lambda m: html.escape(spans[int(m.group(1))], quote=False), rendered)

    def render(self, text: str) -> str:
        protected, spans = self._protect(text)
        return self._restore(_markdown.render(protected), spans)

    def renderInline(self, text: str) -> str:  # noqa: N802 — mirrors markdown-it's API
        protected, spans = self._protect(text)
        return self._restore(_markdown.renderInline(protected), spans)


_md = _Md()
_write_lock = threading.Lock()


def _store() -> Path:
    path = os.getenv("ECHOVAULT_STORE_PATH", "")
    if not path:
        raise HTTPException(500, "ECHOVAULT_STORE_PATH is not set")
    return Path(path)


def _reviews_dir() -> Path:
    return _store() / "reviews"


def _own_log() -> Path:
    return _reviews_dir() / f"{DEVICE}.jsonl"


def _read_json(name: str) -> dict:
    path = _store() / name
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        # Mid-sync partial file: Syncthing replaces atomically, so this is rare and transient
        raise HTTPException(503, f"{name} is being synced, retry shortly")


def _events():
    return read_logs(_reviews_dir()) if _reviews_dir().exists() else []


def _deck():
    """(deck cards incl. staged cards accepted from any device, pending staged items, events)."""
    events = _events()
    cards = _read_json("flashcards.json").get("cards", [])
    staged = _read_json("staged_queue.json").get("pending", [])
    deck, pending = build_deck(cards, staged, events)
    return deck, pending, events


def _context() -> dict[str, dict]:
    """Backfilled context (card_context.json, keyed by card id); inline card fields take precedence."""
    try:
        return _read_json("card_context.json").get("cards", {})
    except HTTPException:
        return {}  # context is optional; never block reviewing on a mid-sync file


def _pick(card: dict, side: dict, camel: str, snake: str):
    """Inline field wins when present (even empty: an answer edit clears a stale explanation)."""
    for key in (camel, snake):
        if key in card and card[key] is not None:
            return card[key]
    return side.get(snake)


def _context_raw(card: dict, sidecar: dict[str, dict], n_choices: int) -> dict:
    side = sidecar.get(card.get("id"), {})
    rationales = _pick(card, side, "optionRationales", "option_rationales") or []
    return {
        "explanation": _pick(card, side, "explanation", "explanation") or "",
        "option_rationales": rationales if n_choices and len(rationales) == n_choices else [],
        "source_excerpt": _pick(card, side, "sourceExcerpt", "source_excerpt") or "",
    }


def _context_view(card: dict, sidecar: dict[str, dict], n_choices: int) -> dict:
    """explanation_html / rationales_html / excerpt_html for a deck card (camelCase) or staged item."""
    raw = _context_raw(card, sidecar, n_choices)
    view = {}
    if raw["explanation"]:
        view["explanation_html"] = _md.render(raw["explanation"])
    if raw["option_rationales"]:
        view["rationales_html"] = [_md.renderInline(r) for r in raw["option_rationales"]]
    if raw["source_excerpt"]:
        view["excerpt_html"] = _md.render(raw["source_excerpt"])
    return view


def _state(cards: list[dict], events):
    created = {c["id"]: (c.get("createdAt") or "1970-01-01")[:10] for c in cards}
    return replay(created, events)


def _card_view(card: dict, schedule, sidecar: dict[str, dict]) -> dict:
    view = {
        "id": card["id"],
        "type": card["type"],
        "question_html": _md.render(card.get("question", "")),
        "answer_html": _md.render(card.get("answer", "")),
        "source_note": card.get("sourceNotePath", ""),
        "due": schedule.due,
        "repetitions": schedule.repetitions,
        "tags": card.get("tags") or [],
        "important": IMPORTANT in (card.get("tags") or []),
    }
    if card["type"] == "mcq":
        view["choices"] = card.get("choices", [])
        view["correct_index"] = card.get("correctIndex", 0)
    elif card["type"] == "tf":
        view["correct_value"] = bool(card.get("correctValue"))
    view.update(_context_view(card, sidecar, len(view.get("choices", []))))
    return view


IMPORTANT = "important"  # reserved tag: the star in Review, Triage and Cards


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "device": DEVICE}


@app.get("/api/queue")
def queue(
    today: str = Query(..., description="Reviewer's local day, YYYY-MM-DD"),
    review_all: bool = Query(False, alias="all"),
    important: bool = Query(False, description="Only starred cards (the reserved 'important' tag)"),
) -> dict:
    cards, _, events = _deck()
    schedules, _ = _state(cards, events)
    due = [c for c in cards if (review_all or schedules[c["id"]].due <= today)
           and (not important or IMPORTANT in (c.get("tags") or []))]
    due.sort(key=lambda c: schedules[c["id"]].due)
    sidecar = _context()
    return {"cards": [_card_view(c, schedules[c["id"]], sidecar) for c in due], "total_cards": len(cards)}


@app.get("/api/staged")
def staged() -> dict:
    """Staged cards no device has accepted or rejected yet."""
    _, pending, _ = _deck()
    sidecar = _context()
    out = []
    for item in pending:
        view = {
            "id": item["id"],
            "type": {"multiple_choice": "mcq", "true_false": "tf"}.get(item.get("type", ""), "qa"),
            "question_html": _md.render(item.get("question", "")),
            "answer_html": _md.render(item.get("answer", "")),
            "source_note": item.get("source_note", ""),
            "generated_at": item.get("generated_at"),
        }
        if isinstance(item.get("origin"), dict):  # chat-recap cards: topic, verdict, chat link
            o = item["origin"]
            view["origin"] = {k: o.get(k) for k in ("kind", "topic", "question", "verdict", "chat_url", "related_notes")}
        if item.get("insight"):  # a paper's key-insight card (backend agents/insight.py)
            view["insight"] = True
        if view["type"] == "mcq":
            view["choices"] = item.get("options") or []
            view["correct_answer"] = item.get("correct_answer")
        elif view["type"] == "tf":
            view["correct_value"] = "true" in (item.get("correct_answer") or item.get("answer") or "").lower()
        view.update(_context_view(item, sidecar, len(view.get("choices", []))))
        # Raw text too, so triage can edit a card before accepting it (edits travel as an "edit" event)
        view["question"] = item.get("question", "")
        view["answer"] = item.get("answer", "")
        view.update(_context_raw(item, sidecar, len(view.get("choices", []))))
        out.append(view)
    return {"cards": out}


class EventBatch(BaseModel):
    events: list[dict]


@app.post("/api/events")
def post_events(batch: EventBatch) -> dict:
    """Append client events to this device's log. Idempotent by event id."""
    now = datetime.now(timezone.utc)
    accepted, duplicates, rejected = [], [], []
    with _write_lock:
        log = _own_log()
        log.parent.mkdir(parents=True, exist_ok=True)
        seen = {e.id for e in parse_lines(log.read_text(encoding="utf-8").splitlines())} if log.exists() else set()
        lines = []
        for raw in batch.events:
            event = parse_event(raw)
            if event is None or event.device != DEVICE:
                rejected.append(raw.get("id"))
                continue
            if event.id in seen:
                duplicates.append(event.id)
                continue
            if event.ts > now + MAX_FUTURE_SKEW:
                raw = {**raw, "ts": now.isoformat(timespec="milliseconds").replace("+00:00", "Z")}
            seen.add(event.id)
            lines.append(json.dumps({**raw, "received_at": now.isoformat()}, separators=(",", ":")))
            accepted.append(event.id)
        if lines:
            with log.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected}


@app.get("/api/stats")
def stats(today: str = Query(..., description="Reviewer's local day, YYYY-MM-DD")) -> dict:
    cards, pending, events = _deck()
    schedules, days = _state(cards, events)
    streak, day = 0, datetime.fromisoformat(today).date()
    if today not in days:
        day -= timedelta(days=1)  # today not reviewed yet doesn't break the streak
    while day.isoformat() in days:
        streak += 1
        day -= timedelta(days=1)
    t = days.get(today)
    mtimes = {p.name: p.stat().st_mtime for p in [_store() / "flashcards.json", _reviews_dir() / "mac.jsonl"] if p.exists()}
    return {
        "today": {"cards_reviewed": t.cards_reviewed, "correct": t.correct, "total_rating": t.total_rating} if t else
                 {"cards_reviewed": 0, "correct": 0, "total_rating": 0},
        "due_count": sum(1 for s in schedules.values() if s.due <= today),
        "total_cards": len(cards),
        "staged_count": len(pending),
        "streak": streak,
        "mac_data_updated_at": {
            name: datetime.fromtimestamp(ts, timezone.utc).isoformat() for name, ts in mtimes.items()
        },
    }


@app.get("/api/cards")
def all_cards(today: str = Query(..., description="Reviewer's local day, YYYY-MM-DD")) -> dict:
    """Every deck card with raw fields (for editing), rendered HTML, schedule and review history."""
    cards, _, events = _deck()
    schedules, _ = _state(cards, events)
    history: dict[str, list[dict]] = {}
    for r in surviving_reviews(events):
        history.setdefault(r.card_id, []).append(
            {"id": r.id, "ts": r.ts_raw, "day": r.day, "quality": r.quality, "device": r.device})
    sidecar = _context()
    out = []
    for card in cards:
        s = schedules[card["id"]]
        view = _card_view(card, s, sidecar)
        reviews = history.get(card["id"], [])
        view.update({
            "question": card.get("question", ""),
            "answer": card.get("answer", ""),
            "tags": card.get("tags", []),
            "created_at": card.get("createdAt"),
            "interval": s.interval,
            "stability": s.stability,
            "difficulty": s.difficulty,
            "retrievability": s.retrievability(today),
            "last_reviewed_at": s.last_reviewed_at,
            "is_due": s.due <= today,
            "history": reviews,
            "lapses": sum(1 for r in reviews if not fsrs.passed(r["quality"])),
            **_context_raw(card, sidecar, len(view.get("choices", []))),
        })
        out.append(view)
    return {"cards": out}


@app.get("/api/activity")
def activity(
    today: str = Query(..., description="Reviewer's local day, YYYY-MM-DD"),
    days: int = Query(182, ge=7, le=730),
    ahead: int = Query(14, ge=1, le=90),
) -> dict:
    """Per-day review counts (heatmap) and how many cards fall due each upcoming day (forecast)."""
    cards, _, events = _deck()
    schedules, day_stats = _state(cards, events)
    end = datetime.fromisoformat(today).date()
    history = []
    for i in range(days - 1, -1, -1):
        d = (end - timedelta(days=i)).isoformat()
        st = day_stats.get(d)
        history.append({"day": d, "reviewed": st.cards_reviewed if st else 0, "correct": st.correct if st else 0})
    forecast = []
    for i in range(ahead):
        d = (end + timedelta(days=i)).isoformat()
        due = sum(1 for s in schedules.values() if (s.due <= d if i == 0 else s.due == d))
        forecast.append({"day": d, "due": due})
    return {"history": history, "forecast": forecast}


@app.get("/api/insights")
def insights_view(today: str = Query(..., description="Reviewer's local day, YYYY-MM-DD")) -> dict:
    """Learning statistics: retention, maturity, difficulty and recall spread, per-topic, struggling cards."""
    cards, _, events = _deck()
    schedules, _ = _state(cards, events)
    return insights.build(cards, schedules, surviving_reviews(events), today)


class _SPAStatic(StaticFiles):
    """Serve index.html for client-side routes (/cards/abc) so deep links and reloads work."""

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or path.startswith("api/") or "." in path.rsplit("/", 1)[-1]:
                raise
            return await super().get_response("index.html", scope)


# Mounted last so /api/* routes take precedence over the static shell.
app.mount("/", _SPAStatic(directory=Path(__file__).parent / "static", html=True), name="static")
