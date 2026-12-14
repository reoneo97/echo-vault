"""Explainer agent — adds context (explanation, per-option rationales, source excerpt) to
existing cards without changing them. Used once to backfill cards that predate these fields.

Runs on CRITIC_MODEL: it is the stronger, cheaper model, and the output is study material the
learner will trust, so accuracy matters more than matching the generator.
"""
from __future__ import annotations

from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from ..card_context import verify_excerpt
from ..config import settings
from ..utils.llm_retry import make_openrouter_model, run_with_fallback


class CardToExplain(BaseModel):
    id: str
    type: str  # standard | multiple_choice | true_false
    question: str
    answer: str
    options: list[str] | None = None
    correct_answer: str | None = None


class CardContext(BaseModel):
    index: int
    explanation: str
    option_rationales: list[str] | None = None
    source_excerpt: str = ""


class ExplainOutput(BaseModel):
    cards: list[CardContext]


class ExplainRequest(BaseModel):
    source_note: str
    note_content: str
    cards: list[CardToExplain]


class ExplainedCard(BaseModel):
    id: str
    explanation: str
    option_rationales: list[str] | None = None
    source_excerpt: str = ""


class ExplainResponse(BaseModel):
    cards: list[ExplainedCard]


_SYSTEM = """You write the explanation a learner reads after answering a flashcard. The cards are \
already final: never change or question the stated correct answer, and never rewrite the question.

For each card return:
- "explanation": 2-3 sentences on WHY the correct answer is correct (for true_false: why the \
statement is true or false). Explain the mechanism or reasoning using the note; do not just restate the answer.
- "option_rationales": multiple_choice only — exactly one short sentence per option, in the given \
order, saying why that option is correct or specifically why it is wrong. null for other types.
- "source_excerpt": 1-4 consecutive sentences copied VERBATIM from the note that support the answer. \
Copy exactly; if no passage supports it, return "".

Return one entry per card index."""

explainer_agent = Agent(
    make_openrouter_model(settings.critic_model, settings.openrouter_api_key),
    system_prompt=_SYSTEM,
    output_type=ExplainOutput,
)

EXPLAIN_SETTINGS = ModelSettings(temperature=0.2, max_tokens=4096)


def _card_text(i: int, c: CardToExplain) -> str:
    lines = [f"Card {i} (type={c.type})", f"  Q: {c.question}", f"  A: {c.answer}"]
    if c.options:
        lines.append("  Options:\n" + "\n".join(f"    {j}. {o}" for j, o in enumerate(c.options)))
    if c.correct_answer:
        lines.append(f"  Correct answer: {c.correct_answer}")
    return "\n".join(lines)


async def explain_cards(req: ExplainRequest) -> ExplainResponse:
    prompt = (
        f"Source note: {req.source_note}\n\nNote:\n{req.note_content[:12000]}\n\n"
        "Cards:\n" + "\n\n".join(_card_text(i, c) for i, c in enumerate(req.cards))
    )
    result = await run_with_fallback(
        explainer_agent, prompt,
        fallback_model_ids=settings.critic_fallback_models,
        api_key=settings.openrouter_api_key,
        model_settings=EXPLAIN_SETTINGS,
    )
    by_index = {c.index: c for c in result.output.cards}
    out = []
    for i, card in enumerate(req.cards):
        ctx = by_index.get(i)
        if ctx is None or not ctx.explanation.strip():
            continue
        rationales = ctx.option_rationales
        if card.type != "multiple_choice" or not rationales or len(rationales) != len(card.options or []):
            rationales = None
        out.append(ExplainedCard(
            id=card.id, explanation=ctx.explanation.strip(), option_rationales=rationales,
            source_excerpt=verify_excerpt(ctx.source_excerpt, req.note_content),
        ))
    return ExplainResponse(cards=out)
