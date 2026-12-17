"""Orchestrator — generator → critic pipeline, drop-in for generate_cards_from_diff.

The API contract (routes.py) is unchanged. Internally, each file's cards go
through the generator (with retrieval tools) then the critic (different model
family) before being returned. Both steps are traced by MLflow autolog.
"""
from __future__ import annotations

import logging

from ..card_context import verify_excerpt
from ..schemas import FlashcardPair, ImageData
from .critic import critique_cards
from .generator import Variant, generate_cards

logger = logging.getLogger(__name__)


async def run_pipeline(
    diff_content: str,
    source_note: str,
    max_cards: int,
    images: list[ImageData] | None = None,
    tags: list[str] | None = None,
    source_content: str = "",
    vault_path: str = "",
    session_id: str = "",
    variant: Variant | None = None,
    meta: dict | None = None,
) -> list[FlashcardPair]:
    """Generator → critic pipeline. Returns cards that survived critic review.

    `source_content` is the full note text used by the critic for groundedness
    checks. Falls back to `diff_content` if not provided (new notes, first run).
    `session_id` groups all notes in the same batch request in MLflow traces.
    `variant` runs an A/B arm's prompt + model instead of the live ones (the critic is the same for
    every arm). `meta`, if given, receives model_used, token counts and generated/approved counts.
    """
    cards = await generate_cards(
        diff_content=diff_content,
        source_note=source_note,
        max_cards=max_cards,
        images=images,
        tags=tags or [],
        vault_path=vault_path,
        session_id=session_id,
        variant=variant,
        meta=meta,
    )

    approved = await critique_cards(
        cards=cards,
        source_content=source_content or diff_content,
        source_note=source_note,
        session_id=session_id,
    )

    # Quotes must really be from the note; drop any the model paraphrased or invented
    note_text = source_content or diff_content
    for card in approved:
        checked = verify_excerpt(card.source_excerpt, note_text)
        if card.source_excerpt and not checked:
            logger.info("Dropped unverifiable source_excerpt for %s: %.80r", source_note, card.source_excerpt)
        card.source_excerpt = checked

    if meta is not None:
        meta.update(generated=len(cards), approved=len(approved))
    logger.info(
        "Pipeline: %d generated → %d approved for %s",
        len(cards), len(approved), source_note,
    )
    return approved
