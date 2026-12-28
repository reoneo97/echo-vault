"""Critic agent — reviews generated cards against rubric.md before response.

Uses a different model family than the generator (CRITIC_MODEL in .env) to
avoid self-approval bias. Reads rubric.md so criteria stay in sync with the
offline judge in evals/judge.py.

Verdict policy (matches rubric.md thresholds):
  approve  — all applicable scores ≥ 4 (returned to caller)
  improve  — any score is 2-3 (returned, with optional improved text)
  reject   — any score < 2, or groundedness < 2 (dropped, logged)
"""
from __future__ import annotations

import logging
import re
from copy import deepcopy
from pathlib import Path
from typing import Literal

import mlflow
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from ..config import settings
from ..schemas import FlashcardPair
from .giveaways import giveaway
from ..utils.llm_retry import make_openrouter_model, run_with_fallback

logger = logging.getLogger(__name__)

RUBRIC_PATH = Path(__file__).parent.parent / "rubric.md"


def _load_rubric() -> str:
    try:
        return RUBRIC_PATH.read_text()
    except OSError:
        logger.warning("rubric.md not found at %s — critic will use minimal criteria", RUBRIC_PATH)
        return "Reject cards that are vague, trivial, or not grounded in the source."


RUBRIC = _load_rubric()

_critic_model = make_openrouter_model(settings.critic_model, settings.openrouter_api_key)

# Room for the critic model's reasoning tokens: at 2048 it often ran out before writing any verdict
CRITIC_SETTINGS = ModelSettings(temperature=0.1, max_tokens=8192)

_CRITIC_SYSTEM = f"""You are a strict flashcard quality critic. Review AI-generated flashcards
against the rubric below and return a structured verdict for each card.

{RUBRIC}

Each card may carry an explanation (and, for multiple_choice, one rationale per option) that the
learner reads after answering. Judge it as part of answer_quality and groundedness: an explanation
or rationale that contradicts the correct answer or the source is a reject unless you supply a
corrected improved_explanation.

Also reject (these came up in human triage):
- multiple_choice where more than one option is correct or defensible according to the source.
  Check every distractor against the WHOLE source, including tables, before approving.
- multiple_choice whose distractors are absurd or obviously wrong (e.g. "Replace SQL databases
  entirely"), so the answer is guessable without knowing the topic. Prefer "improve" with
  better distractors only if you can name peer-level alternatives from the source.
- true_false statements that combine two claims, or that are trivially true.
- cards that refer to "the note", "the text" or "the author" instead of the subject itself.
- trivia: an isolated number, name or acronym expansion that isn't the point of the source.
- test-wise giveaways: "Which is NOT/EXCEPT..." questions, and true/false statements that are
  false only because of an absolute word ("only", "always", "never", "sufficient", "cannot").
  A reader who doesn't know the topic can answer those.
- vague answers to "what is the main purpose/goal/idea of X?": the answer must name the specific
  mechanism ("stores the KV cache in fixed-size blocks so memory isn't fragmented"), not a generic
  benefit ("improves efficiency"). Use "improve" with a specific answer if the source has one.
  A paper's key-insight card (what problem the paper tackles and its key idea; written, multiple
  choice or true/false) is wanted: approve it when the answer names the specific mechanism, even
  though it is broad; reject or improve it only when the answer is generic.
- questions asking "why" or "how" whose answer only says what, without the reason.
- duplicates: a card that tests the same fact as one in the "Already covered" list, even if
  reworded or a different card type. Give the reason as "duplicate of: <covered question>".

Return a JSON verdict for every card index you receive. Be strict — prefer reject over approve
when groundedness is uncertain or the question is vague."""

# Cards that talk about the note instead of the subject ("The note describes PPO as...")
_META_REF = re.compile(
    r"\b(?:the|this) (?:note|notes|text|passage|document|author|hub)(?:'s)?\b(?![-\w])"  # "the note's table"
    r"|\bthe [\w-]+ note\b(?![-\w])"                                                   # "the DeepSeekMath-GRPO note"
    r"|\baccording to the (?:note|source|text)\b(?![-\w])", re.I)


# A true/false "statement" that is really an open question ("Why does...?", "Under what circumstances...?")
_OPEN_QUESTION = re.compile(r"^\s*(?:(?:true or false|t/f)\s*[:\-]\s*)?(?:why|how|what|which|when|where|who|under what|in what)\b", re.I)


def mechanical_rejects(cards: list[FlashcardPair]) -> tuple[list[FlashcardPair], list[dict]]:
    """Drop cards with problems that need no LLM to spot. Returns (kept, dropped)."""
    kept, dropped = [], []
    for c in cards:
        reason = None
        if _META_REF.search(c.question):
            reason = "refers to the note instead of the subject"
        elif c.options and len({o.strip().lower() for o in c.options}) < len(c.options):
            reason = "duplicate options"
        elif c.type == "true_false" and _OPEN_QUESTION.match(c.question):
            reason = "true/false card worded as an open question"
        elif why := giveaway(c):  # left over after the distractor agent's rewrite attempt
            reason = why
        if reason:
            dropped.append({"question": c.question, "reason": reason})
            logger.info("Mechanical reject (%s): %.80r", reason, c.question)
        else:
            kept.append(c)
    return kept, dropped


CRITIC_SYSTEM = _CRITIC_SYSTEM  # public name for the triage eval


class CardVerdict(BaseModel):
    card_index: int
    verdict: Literal["approve", "improve", "reject"]
    reason: str
    improved_question: str | None = None
    improved_answer: str | None = None
    improved_explanation: str | None = None


class CriticResponse(BaseModel):
    verdicts: list[CardVerdict]


critic_agent = Agent(
    _critic_model,
    system_prompt=_CRITIC_SYSTEM,
    output_type=CriticResponse,
)


def _review_prompt(cards: list[FlashcardPair], source_content: str, source_note: str,
                   covered: list[dict] | None) -> str:
    cards_text = "\n\n".join(
        f"Card {i} (type={c.type}):\n  Q: {c.question}\n  A: {c.answer}"
        + (f"\n  Options: {c.options}" if c.options else "")
        + (f"\n  Correct: {c.correct_answer}" if c.correct_answer else "")
        + (f"\n  Explanation: {c.explanation}" if c.explanation else "")
        + (f"\n  Option rationales: {c.option_rationales}" if c.option_rationales else "")
        for i, c in enumerate(cards)
    )
    # The whole note (up to a cap): with only the first 3000 chars the critic approved an MCQ whose
    # "wrong" option was right according to a table further down.
    limit = settings.critic_source_chars
    source = source_content if len(source_content) <= limit else source_content[:limit] + "\n[... note truncated]"
    already = "\n".join(f"- {c['question']} → {c['answer'][:120]}" for c in (covered or [])) or "(none)"
    return (
        f"Source note: {source_note}\n\n"
        f"Source:\n{source}\n\n"
        f"Already covered (existing cards for this and related notes):\n{already}\n\n"
        f"Cards to review:\n{cards_text}\n\n"
        f"Return a verdict for each card (indices 0–{len(cards) - 1})."
    )


async def review_cards(cards: list[FlashcardPair], source_content: str, source_note: str,
                       covered: list[dict] | None = None, agent: Agent | None = None):
    """One critic call: (verdict per card index, the run result). `agent` overrides the live critic
    (the triage eval uses it to try other models)."""
    result = await run_with_fallback(
        agent or critic_agent, _review_prompt(cards, source_content, source_note, covered),
        fallback_model_ids=[] if agent else settings.critic_fallback_models,
        api_key=settings.openrouter_api_key,
        model_settings=CRITIC_SETTINGS,
    )
    return {v.card_index: v for v in result.output.verdicts}, result


async def critique_cards(
    cards: list[FlashcardPair],
    source_content: str,
    source_note: str,
    session_id: str = "",
    covered: list[dict] | None = None,
) -> list[FlashcardPair]:
    """Run critic over generated cards; return those not rejected.

    Rejected cards are logged but not returned. Cards with verdict 'improve'
    are returned with any suggested text applied.
    """
    if not cards:
        return []

    verdict_map, result = await review_cards(cards, source_content, source_note, covered)

    approved: list[FlashcardPair] = []
    rejected_count = 0

    for i, card in enumerate(cards):
        v = verdict_map.get(i)
        if v is None:
            approved.append(card)
            continue

        if v.verdict == "reject":
            rejected_count += 1
            logger.info("Critic rejected card %d from %s: %s", i, source_note, v.reason)
        elif v.verdict == "improve" and (v.improved_question or v.improved_answer or v.improved_explanation):
            improved = deepcopy(card)
            if v.improved_question:
                improved.question = v.improved_question
            if v.improved_answer:
                improved.answer = v.improved_answer
            if v.improved_explanation:
                improved.explanation = v.improved_explanation
                improved.option_rationales = None  # may no longer agree with the corrected explanation
            approved.append(improved)
        else:
            approved.append(card)

    note_slug = source_note.replace("/", "_").replace(".md", "")[:40]
    usage = result.usage()
    with mlflow.start_span(name="critic.usage") as span:
        span.set_attributes({
            "component": "critic",
            "experiment": "echovault-cards",
            "session_id": session_id,
            "note_slug": note_slug,
            "model": settings.critic_model,
            "source_note": source_note,
            "cards_reviewed": len(cards),
            "cards_approved": len(approved),
            "cards_rejected": rejected_count,
            "request_tokens": usage.request_tokens or 0,
            "response_tokens": usage.response_tokens or 0,
            "total_tokens": usage.total_tokens or 0,
        })

    if rejected_count:
        logger.info(
            "Critic: %d/%d cards rejected from %s",
            rejected_count, len(cards), source_note,
        )

    return approved
