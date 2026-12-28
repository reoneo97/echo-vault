"""Staged-card triage from any device. Mirrors plugin/src/core/staged.ts.

staged_queue.json is written only on the Mac (CLI/MCP append, plugin removes). Other
devices record accept/reject events in their own review log instead. Rules:

1. Dedup by event id. Per card, the earliest decision wins, ordered by (ts, device, seq, id).
2. The deck = flashcards.json cards + staged cards whose winning decision is "accept".
   An accepted card keeps its staged id and is created on the decision's day, so reviews
   done before the Mac folds it into flashcards.json still apply afterwards.
3. Once a card is in flashcards.json it stays there, whatever decisions arrive later.
"""
from __future__ import annotations

from .cards import apply_card_events
from .events import DecisionEvent, Event


def winning_decisions(events: list[Event]) -> dict[str, DecisionEvent]:
    unique: dict[str, DecisionEvent] = {}
    for e in events:
        if isinstance(e, DecisionEvent):
            unique.setdefault(e.id, e)
    winners: dict[str, DecisionEvent] = {}
    for e in sorted(unique.values(), key=lambda e: (e.ts, e.device, e.seq, e.id)):
        winners.setdefault(e.card_id, e)
    return winners


def staged_to_card(item: dict, accepted_at: str) -> dict:
    """Convert a staged_queue item into a flashcards.json card (same shape the plugin writes)."""
    kind = {"multiple_choice": "mcq", "true_false": "tf"}.get(item.get("type", ""), "qa")
    card = {
        "id": item["id"], "type": kind,
        "question": item.get("question", ""), "answer": item.get("answer", ""),
        "sourceNotePath": item.get("source_note", ""), "commitHash": None,
        "createdAt": accepted_at, "lastReviewedAt": None, "repetitions": 0,
        "easinessFactor": 2.5, "interval": 0, "nextReviewDate": accepted_at[:10],
        "reviewHistory": [], "tags": ["important"] if item.get("insight") else [],
    }
    if kind == "mcq":
        choices = item.get("options") or []
        correct = item.get("correct_answer") or ""
        card["choices"] = choices
        card["correctIndex"] = choices.index(correct) if correct in choices else 0
    elif kind == "tf":
        card["correctValue"] = "true" in (item.get("correct_answer") or item.get("answer", "")).lower()
    # Context fields ride along only when present, so pre-context cards keep their exact shape
    if item.get("explanation"):
        card["explanation"] = item["explanation"]
    if kind == "mcq" and item.get("option_rationales") and len(item["option_rationales"]) == len(card["choices"]):
        card["optionRationales"] = item["option_rationales"]
    if item.get("source_excerpt"):
        card["sourceExcerpt"] = item["source_excerpt"]
    return card


def build_deck(cards: list[dict], staged: list[dict], events: list[Event]) -> tuple[list[dict], list[dict]]:
    """Return (deck, still-pending staged items)."""
    winners = winning_decisions(events)
    in_deck = {c["id"] for c in cards}
    deck, pending = list(cards), []
    for item in staged:
        if item.get("id") in in_deck:
            continue
        d = winners.get(item.get("id"))
        if d is None:
            pending.append(item)
        elif d.decision == "accept":
            deck.append(staged_to_card(item, d.ts_raw))
    return apply_card_events(deck, events), pending
