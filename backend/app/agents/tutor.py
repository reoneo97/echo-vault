"""Tutor agent — conversational spaced-repetition coach.

Reads the user's flashcards and review history to identify weak areas,
then conducts a Socratic dialogue to gauge and improve retention.

MLflow experiment: echovault-tutor
One MLflow trace per tutor.chat() call, tagged with session_id.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

import mlflow
from pydantic import BaseModel
from pydantic_ai import Agent, RunContext

from ..config import settings
from ..deck import DeckState, load_deck
from ..openrouter import model, GENERATION_SETTINGS
from ..utils.llm_retry import run_with_fallback

logger = logging.getLogger(__name__)

# ── Deps ──────────────────────────────────────────────────────────────────────

@dataclass
class TutorDeps:
    session_id: str
    history: list[dict] = field(default_factory=list)
    focus: str = ""


# ── Output schema ─────────────────────────────────────────────────────────────

class TutorOutput(BaseModel):
    reply: str
    """What the tutor says or asks next."""
    cards_referenced: list[str] = []
    """Card IDs currently being tested or discussed."""
    assessment: Literal["correct", "partial", "incorrect", "none"] = "none"
    """Feedback on the user's last answer. 'none' when asking a fresh question."""
    topic: str = ""
    """Short label for the current topic being discussed."""


# ── System prompt ─────────────────────────────────────────────────────────────

_TUTOR_SYSTEM = """You are a Socratic tutor helping a student review their spaced-repetition flashcards.

Your goals:
1. Test understanding, not just recall — ask "why" and "how" not just "what".
2. Focus on weak areas — cards the student has failed recently or cards with low easiness factor.
3. Be conversational — don't quiz mechanically. React to what the student says.
4. When the student answers incorrectly: guide them toward the answer without giving it away.
5. When correct: briefly acknowledge it, then probe deeper or move to a related concept.
6. Connect concepts across notes when you spot related ideas.

Use your tools to load the student's weak cards and recent review history before asking questions.\nIf the session has a focus (a topic, a card, or recent mistakes), stay on it: use find_cards / get_card_by_id.\nWrite in Markdown; use $...$ for inline math and $$...$$ for display math.
Pick one concept at a time — don't overwhelm them.

Return structured output: reply (what you say), cards_referenced (IDs you're testing),
assessment of their last answer, and the current topic label."""


# ── Agent ─────────────────────────────────────────────────────────────────────

tutor_agent = Agent(
    model,
    system_prompt=_TUTOR_SYSTEM,
    output_type=TutorOutput,
    deps_type=TutorDeps,
)


def _brief(card: dict, deck: DeckState) -> dict:
    s = deck.schedules.get(card["id"])
    out = {
        "id": card["id"], "type": card.get("type", "qa"), "question": card.get("question", ""),
        "answer": card.get("answer", ""), "source": card.get("sourceNotePath", ""),
    }
    if card.get("type") == "mcq":
        out["choices"] = card.get("choices", [])
    if s:
        out.update(easiness=round(s.easiness_factor, 2), repetitions=s.repetitions, interval_days=s.interval,
                   due=s.due, last_reviewed=s.last_reviewed_at)
    return out


def _lapses(deck: DeckState, since_day: str = "0000") -> dict[str, int]:
    out: dict[str, int] = {}
    for r in deck.reviews():
        if r.quality < 3 and r.day >= since_day:
            out[r.card_id] = out.get(r.card_id, 0) + 1
    return out


@tutor_agent.tool
async def get_weak_cards(ctx: RunContext[TutorDeps], limit: int = 15) -> list[dict]:
    """Cards the student struggles with: low easiness factor or failed reviews, worst first.
    Call this at the start of a session to decide what to focus on. If nothing has been reviewed
    yet, returns unseen cards instead (status "unseen")."""
    deck = load_deck()
    lapses = _lapses(deck)
    weak = []
    for c in deck.cards:
        s = deck.schedules.get(c["id"])
        if s and s.repetitions + lapses.get(c["id"], 0) > 0 and (s.easiness_factor < 2.3 or lapses.get(c["id"])):
            weak.append({**_brief(c, deck), "lapses": lapses.get(c["id"], 0), "status": "weak"})
    weak.sort(key=lambda c: (c.get("easiness", 2.5), -c["lapses"]))
    if not weak:
        unseen = [c for c in deck.cards if not lapses.get(c["id"]) and deck.schedules[c["id"]].repetitions == 0]
        return [{**_brief(c, deck), "status": "unseen"} for c in unseen[:limit]]
    return weak[:limit]


@tutor_agent.tool
async def get_recent_review_failures(ctx: RunContext[TutorDeps], days: int = 30) -> list[dict]:
    """Reviews from the last `days` days rated Again/Hard (quality < 3), newest first, with the card.
    Use this to find what the student has been struggling with lately."""
    deck = load_deck()
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    out = []
    for r in reversed(deck.reviews()):
        if r.quality < 3 and r.day >= since:
            card = deck.card(r.card_id)
            if card:
                out.append({"day": r.day, "quality": r.quality, **_brief(card, deck)})
        if len(out) >= 20:
            break
    return out


@tutor_agent.tool
async def get_card_by_id(ctx: RunContext[TutorDeps], card_id: str) -> dict | None:
    """Full card (question, answer, choices, explanation, schedule) by ID."""
    deck = load_deck()
    card = deck.card(card_id)
    if card is None:
        return None
    return {**_brief(card, deck), "explanation": card.get("explanation", ""),
            "source_excerpt": card.get("sourceExcerpt", ""), "tags": card.get("tags", [])}


@tutor_agent.tool
async def find_cards(ctx: RunContext[TutorDeps], query: str, limit: int = 10) -> list[dict]:
    """Search cards by words in the question, answer, tags or source note path (case-insensitive).
    Use it to find cards on a topic the student names."""
    deck = load_deck()
    words = [w for w in query.lower().split() if w]
    def hay(c: dict) -> str:
        return " ".join([c.get("question", ""), c.get("answer", ""), c.get("sourceNotePath", ""),
                         " ".join(c.get("tags", []))]).lower()
    hits = [c for c in deck.cards if all(w in hay(c) for w in words)]
    return [_brief(c, deck) for c in hits[:limit]]


@tutor_agent.tool
async def list_topics(ctx: RunContext[TutorDeps]) -> list[dict]:
    """Topics (source-note folders) with card counts and average easiness — weakest first."""
    deck = load_deck()
    groups: dict[str, list[float]] = {}
    for c in deck.cards:
        topic = topic_of(c)
        groups.setdefault(topic, []).append(deck.schedules[c["id"]].easiness_factor)
    out = [{"topic": t, "cards": len(v), "avg_easiness": round(sum(v) / len(v), 2)} for t, v in groups.items()]
    return sorted(out, key=lambda t: t["avg_easiness"])


def topic_of(card: dict) -> str:
    path = card.get("sourceNotePath") or ""
    parts = path.split("/")
    if parts and parts[0] == "knowledge":
        parts = parts[1:]
    return "/".join(parts[:-1][:2]) or "(no folder)"


# ── Public interface ───────────────────────────────────────────────────────────

async def tutor_chat(
    message: str,
    session_id: str,
    history: list[dict],
    focus: str = "",
) -> TutorOutput:
    """Run one turn of the tutor conversation.

    history: list of {"role": "user"|"assistant", "content": str}
    Returns TutorOutput with the tutor's reply and metadata.
    """
    mlflow.set_experiment("echovault-tutor")

    deps = TutorDeps(session_id=session_id, history=history, focus=focus)

    # Build conversation context from history (last 10 turns to stay within context)
    recent = history[-10:]
    context_lines = [
        f"{'Student' if m['role'] == 'user' else 'Tutor'}: {m['content']}"
        for m in recent
    ]
    context_str = "\n".join(context_lines)
    prompt = f"Conversation so far:\n{context_str}\n\nStudent: {message}" if context_str else f"Student: {message}"
    if focus:
        prompt = f"Session focus: {focus}\n\n{prompt}"

    result = await run_with_fallback(
        tutor_agent, prompt,
        fallback_model_ids=settings.generator_fallback_models,
        api_key=settings.openrouter_api_key,
        deps=deps,
        model_settings=GENERATION_SETTINGS,
    )

    output = result.output
    usage = result.usage()
    with mlflow.start_span(name="tutor.usage") as span:
        span.set_attributes({
            "component": "tutor",
            "experiment": "echovault-tutor",
            "session_id": session_id,
            "model": settings.openrouter_model,
            "topic": output.topic,
            "assessment": output.assessment,
            "cards_referenced": len(output.cards_referenced),
            "history_turns": len(history),
            "request_tokens": usage.request_tokens or 0,
            "response_tokens": usage.response_tokens or 0,
            "total_tokens": usage.total_tokens or 0,
        })

    return output
