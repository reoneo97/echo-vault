"""Orchestrator — generator → critic pipeline, drop-in for generate_cards_from_diff.

The API contract (routes.py) is unchanged. Internally, each file's cards go
through the generator (with retrieval tools) then the critic (different model
family) before being returned. Both steps are traced by MLflow autolog.
"""
from __future__ import annotations

import logging

from ..card_context import verify_excerpt
from ..config import settings
from ..coverage import covered_cards, drop_near_verbatim
from ..schemas import FlashcardPair, ImageData
from .critic import critique_cards, mechanical_rejects
from .distractors import improve as improve_distractors
from .generator import Variant, generate_cards

logger = logging.getLogger(__name__)


def peer_concepts(covered: list[dict]) -> list[str]:
    """Distractor material: titles of related notes and short answers of their cards."""
    seen, out = set(), []
    for c in covered:
        for item in (c["source"].rsplit("/", 1)[-1].removesuffix(".md").replace("-", " "),
                     c["answer"] if len(c["answer"].split()) <= 12 else ""):
            key = item.lower().strip()
            if key and key not in seen and key not in ("true", "false"):
                seen.add(key)
                out.append(item.strip())
    return out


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
    extra_covered: list[dict] | None = None,
    learner_take: str = "",
) -> list[FlashcardPair]:
    """Generator → critic pipeline. Returns cards that survived critic review.

    `source_content` is the full note text used by the critic for groundedness
    checks. Falls back to `diff_content` if not provided (new notes, first run).
    `session_id` groups all notes in the same batch request in MLflow traces.
    `variant` runs an A/B arm's prompt + model instead of the live ones (the critic is the same for
    every arm). `meta`, if given, receives model_used, token counts and generated/approved counts.
    """
    covered: list[dict] = []
    if settings.echovault_store_path:
        try:
            covered = covered_cards(source_note, vault_path)
        except Exception:  # noqa: BLE001 — generation goes on without the coverage list
            logger.warning("coverage lookup failed for %s", source_note, exc_info=True)
    if extra_covered:  # e.g. cards of the notes a chat-recap entry was routed to
        seen = {c["question"] for c in covered}
        covered = [c for c in extra_covered if c["question"] not in seen] + covered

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
        covered=covered,
    )

    # Wrong options from a dedicated agent (and short written cards converted to multiple choice)
    cards = await improve_distractors(cards, source_content or diff_content, learner_take=learner_take,
                                      peers=peer_concepts(covered), meta=meta)

    # Cheap checks before the critic: plain copies of covered cards, and cards that talk about "the note"
    cards, copies = drop_near_verbatim(cards, covered)
    cards, mechanical = mechanical_rejects(cards)
    for d in copies:
        logger.info("Dropped near-copy for %s: %.80r (of %.80r)", source_note, d["question"], d["duplicate_of"])

    approved = await critique_cards(
        cards=cards,
        source_content=source_content or diff_content,
        source_note=source_note,
        session_id=session_id,
        covered=covered,
    )

    # Quotes must really be from the note; drop any the model paraphrased or invented
    note_text = source_content or diff_content
    for card in approved:
        checked = verify_excerpt(card.source_excerpt, note_text)
        if card.source_excerpt and not checked:
            logger.info("Dropped unverifiable source_excerpt for %s: %.80r", source_note, card.source_excerpt)
        card.source_excerpt = checked

    if meta is not None:
        meta.update(generated=len(cards) + len(copies) + len(mechanical), approved=len(approved),
                    dropped_copies=len(copies), dropped_mechanical=len(mechanical), covered=len(covered))
    logger.info(
        "Pipeline: %d generated → %d approved for %s",
        len(cards), len(approved), source_note,
    )
    return approved
