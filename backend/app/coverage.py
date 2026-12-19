"""What is already covered, so generation doesn't repeat it.

Triage on 2026-12-19 found the same facts carded 3+ times across overlapping notes (DPO-vs-PPO,
reinforcement-learning, DeepSeekMath-GRPO) because the generator sees one note at a time. Two layers:

1. `covered_cards` lists the deck + pending cards from this note and its neighbours (linked or
   tag-sharing notes, same folder). The generator is told not to test those facts again.
2. The critic gets the same list and rejects cards that test a covered fact (see critic.py), and
   `drop_near_verbatim` removes plain copies without an LLM call.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from .config import settings
from .deck import read_json
from .staged_queue import load_staged
from .tools.link_graph import related_notes

logger = logging.getLogger(__name__)

MAX_LISTED = 60  # covered cards shown to the generator; nearest neighbours first
_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("""a an the of to in on for and or is are was were be by with as at from that this which what
how why when does do it its into than then their there these those can not no via vs""".split())


def _answer_text(card: dict) -> str:
    """The correct answer of a deck card (plugin shape) or a staged card (backend shape)."""
    if card.get("choices") is not None:  # deck mcq
        choices, i = card.get("choices") or [], card.get("correctIndex", 0)
        return choices[i] if 0 <= i < len(choices) else ""
    if card.get("correctValue") is not None:  # deck tf
        return "True" if card["correctValue"] else "False"
    return card.get("correct_answer") or card.get("answer") or ""


def _neighbours(note_path: str, vault_path: str) -> dict[str, int]:
    """note path -> closeness rank (0 = this note, 1 = linked/tag-sharing, 2 = same folder)."""
    ranks = {note_path: 0}
    if vault_path:
        try:
            for r in related_notes(note_path, vault_path, hops=1):
                ranks.setdefault(r["path"], 1)
        except Exception:  # noqa: BLE001 — coverage is best effort
            logger.debug("related_notes failed for %s", note_path, exc_info=True)
    return ranks


def covered_cards(note_path: str, vault_path: str = "", store: Path | None = None) -> list[dict]:
    """Deck + pending staged cards from this note and its neighbours: [{question, answer, source}]."""
    if store is None:
        if not settings.echovault_store_path:
            return []
        store = Path(settings.echovault_store_path)
    ranks = _neighbours(note_path, vault_path)
    folder = note_path.rsplit("/", 1)[0] + "/" if "/" in note_path else ""

    def rank(source: str) -> int | None:
        if source in ranks:
            return ranks[source]
        if folder and source.startswith(folder) and "/" not in source[len(folder):]:
            return 2
        return None

    deck = read_json(store / "flashcards.json", {"cards": []}).get("cards", [])
    pending = load_staged(store).get("pending", [])
    seen, out = set(), []
    for card, source in [(c, c.get("sourceNotePath", "")) for c in deck] + [(c, c.get("source_note", "")) for c in pending]:
        r = rank(source)
        q = (card.get("question") or "").strip()
        if r is None or not q or q in seen:
            continue
        seen.add(q)
        out.append({"question": q, "answer": _answer_text(card), "source": source, "rank": r})
    out.sort(key=lambda c: c["rank"])
    return out[:MAX_LISTED]


def coverage_prompt(covered: list[dict]) -> str:
    """The block appended to the generator's user message."""
    if not covered:
        return ""
    lines = "\n".join(f"- {c['question']} → {c['answer'][:120]}" for c in covered)
    return (
        "\n\nThese cards already exist for this note or closely related notes. Do NOT write cards that "
        "test the same fact again, even reworded or as a different card type. Cover what they miss; if "
        f"nothing important is left, return fewer cards or none:\n{lines}"
    )


def _text(card) -> str:
    """What a card tests: question plus correct answer."""
    if isinstance(card, dict):
        return f"{card.get('question', '')} {card.get('answer', '')}".strip()
    answer = card.correct_answer if card.correct_answer else card.answer
    return f"{card.question} {answer}".strip()


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


def _jaccard(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def drop_near_verbatim(cards: list, covered: list[dict]) -> tuple[list, list[dict]]:
    """Drop new cards that nearly repeat the wording of a covered card or an earlier card in the batch.

    Only a safety net for copies: rewordings are left to the generator instruction and the critic,
    which see the covered list. (Embeddings were tried: on real cards, true duplicates and different
    facts from the same note scored the same, 0.65-0.76 cosine, so no threshold separated them.)"""
    if not cards or settings.dedup_word_threshold <= 0:
        return list(cards), []
    pool = [(_text(c), c["question"]) for c in covered]
    kept, dropped = [], []
    for card in cards:
        text = _text(card)
        best = max(((_jaccard(text, t), q) for t, q in pool), default=(0.0, ""))
        if best[0] >= settings.dedup_word_threshold:
            dropped.append({"question": card.question, "duplicate_of": best[1], "overlap": round(best[0], 3)})
        else:
            kept.append(card)
            pool.append((text, card.question))
    return kept, dropped
