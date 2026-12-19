"""Generator agent — flashcard_agent with on-demand retrieval tools.

Tools are called by the model mid-reasoning, not fetched upfront. The model
decides whether it needs existing coverage or related notes before generating.
"""
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field

import mlflow
from pydantic_ai import Agent, BinaryContent, RunContext

from ..config import settings
from ..coverage import coverage_prompt
from ..openrouter import CARD_CONTEXT_PROMPT, FLASHCARD_PROMPT, GENERATION_SETTINGS, model, normalize_image_refs
from ..schemas import FlashcardPair, GenerateResponse, ImageData
from ..tools.card_store import get_cards_for_note, get_cards_for_tags
from ..tools.link_graph import related_notes
from ..utils.llm_retry import make_openrouter_model, run_with_fallback

logger = logging.getLogger(__name__)


@dataclass
class GeneratorDeps:
    source_note: str
    vault_path: str
    tags: list[str] = field(default_factory=list)


async def existing_cards_for_note(ctx: RunContext[GeneratorDeps]) -> list[dict]:
    """Return approved flashcards already generated for this note. Call this
    to avoid duplicating cards that already exist for the same source."""
    try:
        cards = get_cards_for_note(ctx.deps.source_note)
        return [{"question": c.get("question"), "type": c.get("type")} for c in cards]
    except RuntimeError:
        return []


async def existing_cards_for_tags(ctx: RunContext[GeneratorDeps]) -> list[dict]:
    """Return approved flashcards that share tags with this note. Call this to
    check topic-level coverage before generating cards on a concept."""
    try:
        cards = get_cards_for_tags(ctx.deps.tags)
        return [
            {
                "question": c.get("question"),
                "type": c.get("type"),
                "source": c.get("sourceNotePath"),
            }
            for c in cards
        ]
    except RuntimeError:
        return []


async def notes_related_to_this(ctx: RunContext[GeneratorDeps], hops: int = 1) -> list[dict]:
    """Return notes linked to or sharing tags with this note (up to `hops` away).
    Use this to author 'connection' cards that bridge concepts across notes."""
    if not ctx.deps.vault_path:
        return []
    try:
        return related_notes(ctx.deps.source_note, ctx.deps.vault_path, hops=hops)
    except Exception:
        return []


TOOLS = [existing_cards_for_note, existing_cards_for_tags, notes_related_to_this]


def build_generator_agent(system_prompt: str, model_id: str | None = None) -> Agent:
    """A generator agent with the given system prompt (and model; default = the live model)."""
    m = model if model_id is None else make_openrouter_model(model_id, settings.openrouter_api_key)
    return Agent(m, system_prompt=system_prompt, output_type=GenerateResponse,
                 deps_type=GeneratorDeps, tools=TOOLS)


generator_agent = build_generator_agent(FLASHCARD_PROMPT)


@dataclass(frozen=True)
class Variant:
    """One arm of an A/B test: a registry prompt + a model. `prompt_text` excludes CARD_CONTEXT_PROMPT."""
    prompt_ref: str
    prompt_version: str
    prompt_text: str
    model: str

    def info(self) -> dict:
        return {"prompt": self.prompt_ref, "prompt_version": self.prompt_version, "model": self.model}


_variant_agents: dict[tuple[str, str], Agent] = {}


def agent_for(variant: Variant) -> Agent:
    key = (variant.prompt_text, variant.model)
    if key not in _variant_agents:
        _variant_agents[key] = build_generator_agent(variant.prompt_text + CARD_CONTEXT_PROMPT, variant.model)
    return _variant_agents[key]


def fallbacks_for(model_id: str) -> list[str]:
    """Provider fallbacks that keep the same model, so an A/B arm never silently becomes another model."""
    same = [m for m in settings.generator_fallback_models if m.split(":")[0] == model_id]
    return same or [f"{model_id}:nitro"]


def _model_used(result) -> str:
    try:
        return result.all_messages()[-1].model_name or ""
    except Exception:  # noqa: BLE001 — informational only
        return ""


async def generate_cards(
    diff_content: str,
    source_note: str,
    max_cards: int,
    images: list[ImageData] | None = None,
    tags: list[str] | None = None,
    vault_path: str = "",
    session_id: str = "",
    variant: Variant | None = None,
    meta: dict | None = None,
    covered: list[dict] | None = None,
) -> list[FlashcardPair]:
    """Run the generator agent and return the cards it produces.

    `variant` swaps in an A/B arm's prompt and model. `meta`, if given, receives the model that
    actually answered and token usage. `covered` (coverage.covered_cards) lists cards that already
    exist for this and related notes, which the model is told not to repeat."""
    agent = agent_for(variant) if variant else generator_agent
    fallback_ids = fallbacks_for(variant.model) if variant else settings.generator_fallback_models
    deps = GeneratorDeps(
        source_note=source_note,
        vault_path=vault_path,
        tags=tags or [],
    )

    user_message = f"Source note: {source_note}\n\nNew content:\n{diff_content}"
    if max_cards:
        user_message += (f"\n\nGenerate at most {max_cards} flashcards. That is a ceiling, not a target: "
                         "write fewer (or none) if the content is thin, unfinished or already covered.")
    user_message += coverage_prompt(covered or [])

    if images:
        user_message += (
            f"\n\nThe content references {len(images)} image(s). "
            "Examine the images and generate flashcards about their visual content as well. "
            "When referencing an image in a question, use exactly this Obsidian syntax: ![[filename]] "
            "(e.g. ![[Pasted image 20230912.png]]). Do not use any other format."
        )
        message_parts: list = [user_message]
        for img in images:
            image_bytes = base64.b64decode(img.data)
            message_parts.append(BinaryContent(data=image_bytes, media_type=img.media_type))
        result = await run_with_fallback(
            agent, message_parts,
            fallback_model_ids=fallback_ids,
            api_key=settings.openrouter_api_key,
            deps=deps, model_settings=GENERATION_SETTINGS,
        )
    else:
        result = await run_with_fallback(
            agent, user_message,
            fallback_model_ids=fallback_ids,
            api_key=settings.openrouter_api_key,
            deps=deps, model_settings=GENERATION_SETTINGS,
        )

    cards = result.output.cards[:max_cards]
    for card in cards:
        card.question = normalize_image_refs(card.question)
        card.answer = normalize_image_refs(card.answer)

    # Log component-level usage to the active MLflow trace
    note_slug = source_note.replace("/", "_").replace(".md", "")[:40]
    usage = result.usage()
    with mlflow.start_span(name="generator.usage") as span:
        span.set_attributes({
            "component": "generator",
            "experiment": "echovault-cards",
            "session_id": session_id,
            "note_slug": note_slug,
            "model": variant.model if variant else settings.openrouter_model,
            "prompt_version": variant.prompt_version if variant else "live",
            "source_note": source_note,
            "cards_generated": len(cards),
            "request_tokens": usage.request_tokens or 0,
            "response_tokens": usage.response_tokens or 0,
            "total_tokens": usage.total_tokens or 0,
        })
    if meta is not None:
        meta.update(model_used=_model_used(result), input_tokens=usage.request_tokens or 0,
                    output_tokens=usage.response_tokens or 0)

    return cards
