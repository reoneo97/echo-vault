"""Review event log format, shared with the plugin.

Each device appends to its own EchoVault/reviews/<device>.jsonl — one writer per
file, so syncing never conflicts. One JSON object per line:

  {"v":1,"id":"<uuid>","type":"review","card_id":"k3f9x2ab","quality":4,
   "ts":"2026-11-15T01:17:01.996Z","day":"2026-11-15","device":"phone","seq":412}
  {"v":1,"id":"<uuid>","type":"undo","target":"<review event id>", ...same tail}
  {"v":1,"id":"<uuid>","type":"accept","card_id":"<staged card id>", ...same tail}   (or "reject")
     optional on accept/reject: "reasons": ["too-easy", ...] (from REASONS), "comment": "free text"
  {"v":1,"id":"<uuid>","type":"create","card_id":"<new id>","card":{...CARD_FIELDS}, ...same tail}
  {"v":1,"id":"<uuid>","type":"edit","card_id":"<id>","fields":{...subset of CARD_FIELDS}, ...same tail}
  {"v":1,"id":"<uuid>","type":"delete","card_id":"<id>", ...same tail}
     card events are applied in (ts, device, seq, id) order on top of flashcards.json (see cards.py)

  id     — client-generated at tap time; the idempotency key
  ts     — UTC time of the tap (not of receipt)
  day    — reviewer's local calendar date; drives due dates and daily stats
  seq    — per-device monotonic counter, a tie-breaker only
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

EVENT_VERSION = 1

# Triage reason tags; must match REASONS in plugin/src/core/review-events.ts and static/app.js
REASONS = ("too-easy", "duplicate", "inaccurate", "vague", "not-worth-knowing", "needs-context", "great")
MAX_COMMENT = 2000


@dataclass(frozen=True)
class ReviewEvent:
    id: str
    card_id: str
    quality: int
    ts: datetime
    ts_raw: str
    day: str
    device: str
    seq: int


@dataclass(frozen=True)
class UndoEvent:
    id: str
    target: str
    ts: datetime
    day: str
    device: str
    seq: int


@dataclass(frozen=True)
class DecisionEvent:
    """Accept/reject of a staged card. The card keeps its staged id once accepted."""
    id: str
    card_id: str
    decision: str  # "accept" | "reject"
    ts: datetime
    ts_raw: str
    day: str
    device: str
    seq: int
    reasons: tuple[str, ...] = ()
    comment: str = ""


@dataclass(frozen=True)
class CardEvent:
    """Create / edit / delete of a deck card from any device; the Mac plugin folds these into flashcards.json."""
    id: str
    card_id: str
    action: str  # "create" | "edit" | "delete"
    ts: datetime
    ts_raw: str
    day: str
    device: str
    seq: int
    fields: dict | None = None  # create: the full card; edit: the changed fields


Event = ReviewEvent | UndoEvent | DecisionEvent | CardEvent

CARD_TYPES = ("qa", "mcq", "tf")
MAX_TEXT = 10000
MAX_CHOICES = 8


def _text(value, *, required: bool = False) -> bool:
    return isinstance(value, str) and len(value) <= MAX_TEXT and (bool(value.strip()) or not required)


def _str_list(value, lo: int, hi: int) -> bool:
    return isinstance(value, list) and lo <= len(value) <= hi and all(_text(v) for v in value)


# field -> validator; exactly mirrored in plugin/src/core/review-events.ts (CARD_FIELD_CHECKS)
CARD_FIELDS = {
    "type": lambda v: v in CARD_TYPES,
    "question": lambda v: _text(v, required=True),
    "answer": lambda v: _text(v),
    "choices": lambda v: _str_list(v, 2, MAX_CHOICES),
    "correctIndex": lambda v: _is_int(v) and 0 <= v < MAX_CHOICES,
    "correctValue": lambda v: isinstance(v, bool),
    "explanation": lambda v: _text(v),
    "optionRationales": lambda v: _str_list(v, 0, MAX_CHOICES),
    "sourceExcerpt": lambda v: _text(v),
    "sourceNotePath": lambda v: _text(v),
    "tags": lambda v: _str_list(v, 0, 50),
}


def _valid_fields(fields) -> bool:
    return (isinstance(fields, dict) and bool(fields)
            and all(k in CARD_FIELDS and CARD_FIELDS[k](v) for k, v in fields.items()))


# Strict formats so the TypeScript parser (plugin/src/core/review-events.ts) accepts exactly the same lines.
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_ts(value: str) -> datetime:
    if not isinstance(value, str) or not _TS_RE.match(value):
        raise ValueError("ts must be ISO 8601 with a UTC offset")
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    # JS Dates have millisecond precision; truncate so ordering matches
    return ts.replace(microsecond=ts.microsecond // 1000 * 1000)


def parse_event(raw: dict) -> Event | None:
    """Return the event, or None if the object is not a valid v1 event."""
    try:
        if raw.get("v") != EVENT_VERSION or not _is_int(raw.get("v")):
            return None
        strings = [raw["id"], raw["device"], raw["day"]]
        if not all(isinstance(s, str) and s for s in strings) or not _DAY_RE.match(raw["day"]):
            return None
        if not _is_int(raw["seq"]):
            return None
        common = dict(
            id=raw["id"],
            ts=_parse_ts(raw["ts"]),
            day=date.fromisoformat(raw["day"]).isoformat(),
            device=raw["device"],
            seq=raw["seq"],
        )
        if raw["type"] == "review":
            quality = raw["quality"]
            if not _is_int(quality) or not 0 <= quality <= 5:
                return None
            if not isinstance(raw["card_id"], str) or not raw["card_id"]:
                return None
            return ReviewEvent(card_id=raw["card_id"], quality=quality, ts_raw=raw["ts"], **common)
        if raw["type"] == "undo":
            if not isinstance(raw["target"], str) or not raw["target"]:
                return None
            return UndoEvent(target=raw["target"], **common)
        if raw["type"] in ("accept", "reject"):
            if not isinstance(raw["card_id"], str) or not raw["card_id"]:
                return None
            reasons = raw.get("reasons", [])
            comment = raw.get("comment", "")
            if not isinstance(reasons, list) or not all(r in REASONS for r in reasons):
                return None
            if not isinstance(comment, str) or len(comment) > MAX_COMMENT:
                return None
            return DecisionEvent(card_id=raw["card_id"], decision=raw["type"], ts_raw=raw["ts"],
                                 reasons=tuple(reasons), comment=comment, **common)
        if raw["type"] in ("create", "edit", "delete"):
            if not isinstance(raw["card_id"], str) or not raw["card_id"]:
                return None
            fields = None
            if raw["type"] == "create":
                fields = raw["card"]
                if not _valid_fields(fields) or "type" not in fields or "question" not in fields:
                    return None
            elif raw["type"] == "edit":
                fields = raw["fields"]
                if not _valid_fields(fields):
                    return None
            return CardEvent(card_id=raw["card_id"], action=raw["type"], ts_raw=raw["ts"],
                             fields=dict(fields) if fields is not None else None, **common)
    except (KeyError, TypeError, ValueError):
        return None
    return None


def parse_lines(lines) -> list[Event]:
    """Parse JSONL, skipping blank, torn or invalid lines (a partial last line is normal mid-sync)."""
    events = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(raw, dict) and (event := parse_event(raw)) is not None:
            events.append(event)
    return events


def read_logs(reviews_dir: Path) -> list[Event]:
    """Read every device log, including Syncthing *.sync-conflict-* copies."""
    events: list[Event] = []
    for path in sorted(reviews_dir.glob("*.jsonl")):
        events.extend(parse_lines(path.read_text(encoding="utf-8", errors="replace").splitlines()))
    return events
