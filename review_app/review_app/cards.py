"""Card create / edit / delete events applied on top of the deck. Mirrors plugin/src/core/card-events.ts;
the shared spec is fixtures/card-event-cases.json.

Rules
- Card events apply in (ts, device, seq, id) order; duplicate ids count once.
- create: adds the card unless the id already exists or was deleted. createdAt = event ts.
- edit: sets the given fields on an existing card (missing card -> ignored). Changing the answer
  (type/answer/choices/correctIndex/correctValue) without supplying a new explanation clears the
  explanation and option rationales (explanation "" overrides card_context.json) so stale "why" text
  never contradicts the new answer. Type changes drop the other types' fields.
- delete: removes the card; a later create with the same id is ignored.
- An event whose result would be an invalid card (e.g. correctIndex out of range) is ignored whole.
Applying the same events to a deck that already contains their effect is a no-op, which is what lets
the Mac plugin fold them into flashcards.json and keep replaying.
"""
from __future__ import annotations

from .events import CardEvent, Event

ANSWER_FIELDS = ("type", "answer", "choices", "correctIndex", "correctValue")
TYPE_FIELDS = {"mcq": ("choices", "correctIndex", "optionRationales"), "tf": ("correctValue",)}


def _normalise(card: dict) -> dict | None:
    kind = card.get("type")
    for other, keys in TYPE_FIELDS.items():
        if other != kind:
            for k in keys:
                card.pop(k, None)
    if not isinstance(card.get("question"), str) or not card["question"].strip():
        return None
    if kind == "mcq":
        choices = card.get("choices")
        idx = card.get("correctIndex", 0)
        if not isinstance(choices, list) or len(choices) < 2 or not 0 <= idx < len(choices):
            return None
        card["correctIndex"] = idx
        if "optionRationales" in card and card["optionRationales"] and len(card["optionRationales"]) != len(choices):
            card["optionRationales"] = []
    elif kind == "tf":
        if not isinstance(card.get("correctValue"), bool):
            return None
    elif kind != "qa":
        return None
    return card


def new_card(card_id: str, fields: dict, created_at: str) -> dict | None:
    card = {
        "id": card_id, "answer": "", "sourceNotePath": "manual", "commitHash": None,
        "createdAt": created_at, "lastReviewedAt": None, "repetitions": 0, "easinessFactor": 2.5,
        "interval": 0, "nextReviewDate": created_at[:10], "reviewHistory": [], "tags": [],
        **fields,
    }
    return _normalise(card)


def edited_card(card: dict, fields: dict) -> dict | None:
    out = {**card, **fields}
    if any(k in fields for k in ANSWER_FIELDS) and "explanation" not in fields:
        out["explanation"] = ""
        out["optionRationales"] = []
    return _normalise(out)


def card_events(events: list[Event]) -> list[CardEvent]:
    unique = {e.id: e for e in events if isinstance(e, CardEvent)}
    return sorted(unique.values(), key=lambda e: (e.ts, e.device, e.seq, e.id))


def apply_card_events(deck: list[dict], events: list[Event]) -> list[dict]:
    """Return the deck with every card event applied (input is not mutated)."""
    by_id = {c["id"]: c for c in deck}
    order = [c["id"] for c in deck]
    deleted: set[str] = set()
    for e in card_events(events):
        if e.action == "create":
            if e.card_id in by_id or e.card_id in deleted:
                continue
            card = new_card(e.card_id, e.fields or {}, e.ts_raw)
            if card is not None:
                by_id[e.card_id] = card
                order.append(e.card_id)
        elif e.action == "edit":
            if e.card_id in by_id:
                card = edited_card(by_id[e.card_id], e.fields or {})
                if card is not None:
                    by_id[e.card_id] = card
        elif e.action == "delete":
            deleted.add(e.card_id)
            by_id.pop(e.card_id, None)
    return [by_id[i] for i in order if i in by_id]
