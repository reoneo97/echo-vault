"""Card context (explanation, per-option rationales, source excerpt) — shared helpers.

New cards get these fields inline from the generator. Cards that predate them are
backfilled into EchoVault/card_context.json (keyed by card id) by `cli backfill-context`,
because flashcards.json is owned by the plugin and must not be written from Python.
"""
from __future__ import annotations

import re

_MD = re.compile(r"[*_`#>\[\]]")
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*")


def _norm(text: str) -> str:
    return " ".join(_MD.sub("", text).split()).casefold()


def verify_excerpt(excerpt: str, note: str) -> str:
    """Return the excerpt if it really appears in the note (ignoring markdown/whitespace/case;
    '...' may elide text between pieces, in order), else "". A fabricated quote is worse than none."""
    if not excerpt.strip() or not note:
        return ""
    hay = _norm(note)
    pos = 0
    pieces = [p for p in (_norm(x) for x in _ELLIPSIS.split(excerpt.strip().strip('"“”'))) if p]
    if not pieces:
        return ""
    for piece in pieces:
        i = hay.find(piece, pos)
        if i < 0:
            return ""
        pos = i + len(piece)
    return excerpt.strip()


def has_context(card: dict) -> bool:
    return bool(card.get("explanation"))


# ── Sidecar store: EchoVault/card_context.json (Mac CLI is the only writer) ─────

import json
import os
from pathlib import Path

CONTEXT_FILENAME = "card_context.json"
CONTEXT_VERSION = 1


def load_context(store: Path) -> dict[str, dict]:
    path = store / CONTEXT_FILENAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data.get("cards", {}) if isinstance(data, dict) else {}


def save_context(store: Path, cards: dict[str, dict]) -> None:
    tmp = store / (CONTEXT_FILENAME + ".tmp")
    tmp.write_text(json.dumps({"version": CONTEXT_VERSION, "cards": cards}, indent=1, ensure_ascii=False))
    os.replace(tmp, store / CONTEXT_FILENAME)


def to_explain_input(card: dict) -> dict:
    """Normalise a deck card (plugin camelCase) or staged item (snake_case) to the explainer's input."""
    if "sourceNotePath" in card:  # flashcards.json card
        kind = {"mcq": "multiple_choice", "tf": "true_false"}.get(card.get("type"), "standard")
        out = {"id": card["id"], "type": kind, "question": card.get("question", ""), "answer": card.get("answer", "")}
        if kind == "multiple_choice":
            choices = card.get("choices") or []
            out["options"] = choices
            idx = card.get("correctIndex", 0)
            out["correct_answer"] = choices[idx] if 0 <= idx < len(choices) else None
        elif kind == "true_false":
            out["correct_answer"] = "True" if card.get("correctValue") else "False"
        return out
    return {k: card.get(k) for k in ("id", "type", "question", "answer", "options", "correct_answer")} | {
        "type": card.get("type") or "standard", "question": card.get("question") or "", "answer": card.get("answer") or "",
    }


def source_of(card: dict) -> str:
    return card.get("sourceNotePath") or card.get("source_note") or ""
