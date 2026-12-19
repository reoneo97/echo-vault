"""Card wordings that give the answer away to a test-wise reader (Triage review 2026-12-19).

On Reo's 91 decided cards: "Which is NOT..." questions were rejected 2/2, and true/false statements
whose answer is False because of an absolute word ("only", "always", "sufficient") 4/5. Anyone who has
sat an exam knows those overstated claims are false, so the card tests nothing. "What is the main
purpose of X?" isn't a giveaway by itself (8 of 20 were kept), but 6 of the rest needed their vague
answer rewritten, so it is counted, not blocked.

The generator and critic are told to avoid these; this module is the safety net. Flagged cards go to
the distractor agent to be rewritten as multiple choice (the misconception becomes a distractor), and
any still flagged afterwards are dropped (critic.mechanical_rejects).
"""
from __future__ import annotations

import re

ABSOLUTE = re.compile(r"\b(only|always|never|entirely|exclusively|solely|sufficient|sufficiently|cannot|"
                      r"can't|at all|no longer|none)\b", re.I)
NOT_QUESTION = re.compile(r"\b(NOT|EXCEPT)\b|\bis not (?:a|an|one of)\b|\bwhich .* is not\b")
HEADLINE = re.compile(r"\b(primary|main|key)\s+(goal|purpose|idea|benefit|advantage|reason)\b|\bwhat is the (goal|purpose) of\b",
                      re.I)


def _get(card, key):
    if isinstance(card, dict):
        v = card.get(key)
    else:
        v = getattr(card, key, None)
    return getattr(v, "value", v)  # CardType enum -> str


def giveaway(card) -> str | None:
    """Why the card's wording gives it away, or None."""
    kind, q = _get(card, "type"), _get(card, "question") or ""
    if kind == "multiple_choice" and NOT_QUESTION.search(q):
        return "NOT/EXCEPT question"
    if kind == "true_false" and str(_get(card, "correct_answer") or "").strip().lower() == "false" and ABSOLUTE.search(q):
        return "true/false hinging on an absolute word"
    return None


def headline(card) -> bool:
    return bool(HEADLINE.search(_get(card, "question") or ""))


def pattern_counts(cards) -> dict:
    """Per-run counts, for evals and comparisons."""
    cards = list(cards)
    return {
        "cards": len(cards),
        "not_questions": sum(giveaway(c) == "NOT/EXCEPT question" for c in cards),
        "absolute_false_tf": sum(giveaway(c) == "true/false hinging on an absolute word" for c in cards),
        "headline_questions": sum(headline(c) for c in cards),
    }
