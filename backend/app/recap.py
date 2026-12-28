"""Chat recaps (`type: chat-recap`): summaries of Claude chats, carded one question at a time.

A recap packs dozens of questions on unrelated topics into one note, and each question carries a
verdict on Reo's own take (Corrected / Confirmed / ...). Treated as one ordinary note it would get
five cards and lose most of that, so a recap is:

1. SPLIT  into entries, deterministically, from its fixed markdown layout (see RECAP_FORMAT below).
2. BUDGETED per entry by verdict: a corrected misconception is worth the most cards, something
   already confirmed the fewest, an "unstated in the paper" guess none. No per-note limit.
3. ROUTED to the vault notes on the same topic (embedding similarity), whose existing cards join the
   coverage list so a recap doesn't re-card what a note already covers.
4. GENERATED per entry through the normal generator -> critic pipeline, with the recap prompt, and
   staged with an `origin` block (topic, verdict, chat link, related notes) that Triage shows.

Only entries whose text is new since the last run are processed, so appending to a recap later only
cards the additions.

RECAP_FORMAT (what the parser relies on):
    ## Section
    ### Topic (date) · [chat](https://claude.ai/chat/...)
    **Q: question**
    - *Your take:* ...            (optional)
    - *Concept:* ...              (optional)
    - *Clarification:* **Verdict.** ...
  plus bullets `- **Topic (date)** · [chat](url): text` for short chats. Sections without either
  shape (e.g. "Recurring patterns") are skipped.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from .config import settings
from .paths import data_dir

logger = logging.getLogger(__name__)

RECAP_TYPE = "chat-recap"
RECAP_PROMPT_NAME = "echovault-recap-generator"
EMBED_URL = "https://openrouter.ai/api/v1/embeddings"

# Cards per entry by verdict. A wrong take that got corrected is the most valuable thing a recap holds.
BUDGET = {"corrected": 2, "refined": 2, "answered": 1, "info": 1, "confirmed": 1, "unstated": 0}

_FM = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_TOPIC = re.compile(r"^###\s+(.+?)\s*$")
_SECTION = re.compile(r"^##\s+(.+?)\s*$")
_LINK = re.compile(r"\[chat\]\((https?://[^)]+)\)")
_Q = re.compile(r"^\*\*Q:\s*(.+?)\*\*\s*$")
_BULLET = re.compile(r"^-\s+\*\*(.+?)\*\*\s*·\s*\[chat\]\((https?://[^)]+)\):\s*(.+)$")
_FIELD = re.compile(r"^-\s+\*(Your take[^*]*|Concept|Clarification):\*\s*(.*)$")
_VERDICT = re.compile(r"^\*\*(.+?)\*\*")


@dataclass
class Entry:
    section: str
    topic: str
    chat_url: str
    question: str
    take: str = ""
    concept: str = ""
    clarification: str = ""
    verdict: str = "info"
    text: str = ""  # the entry's raw markdown, used as the card source
    key: str = field(default="")

    @property
    def budget(self) -> int:
        return BUDGET.get(self.verdict, 1)


def is_recap(content: str) -> bool:
    m = _FM.match(content)
    if not m:
        return False
    for line in m.group(1).splitlines():
        if line.startswith("type:"):
            return line.split(":", 1)[1].split("#", 1)[0].strip().strip("\"'").lower() == RECAP_TYPE
    return False


def classify(clarification: str, take: str = "") -> str:
    """Verdict class from the clarification's leading bold phrase ("**Partly corrected.**")."""
    m = _VERDICT.match(clarification.strip())
    head = (m.group(1) if m else "").lower()
    if not clarification.strip():
        return "info"
    if "corrected" in head or head.startswith(("not covered", "no.")) and take:
        return "corrected"
    if head.startswith(("unstated", "not stated")):
        return "unstated"
    if head.startswith(("refined", "mostly", "close, but", "it depends", "\"remedial\"", "partly")):
        return "refined"
    if head.startswith("confirmed"):
        return "confirmed"
    if head:
        return "answered"  # a direct answer ("No.", "Per image.", "Yes, it's purely local")
    return "info"


def _clean_topic(raw: str) -> tuple[str, str]:
    link = _LINK.search(raw)
    topic = _LINK.sub("", raw).replace("·", "").strip()
    return topic, link.group(1) if link else ""


def split_entries(content: str) -> list[Entry]:
    body = content[_FM.match(content).end():] if _FM.match(content) else content
    entries: list[Entry] = []
    section = topic = url = ""
    cur: Entry | None = None
    lines: list[str] = []
    last_field = None

    def close():
        nonlocal cur, lines
        if cur is not None:
            cur.text = "\n".join(lines).strip()
            cur.verdict = classify(cur.clarification, cur.take)
            cur.key = hashlib.sha256(f"{cur.topic}|{cur.question}".encode()).hexdigest()[:12]
            entries.append(cur)
        cur, lines = None, []

    for line in body.splitlines():
        if m := _SECTION.match(line):
            close()
            section, topic, url = m.group(1), "", ""
            continue
        if m := _TOPIC.match(line):
            close()
            topic, url = _clean_topic(m.group(1))
            continue
        if line.strip() == "---" or line.startswith("# "):
            close()
            continue
        if m := _Q.match(line.strip()):
            close()
            if topic:
                cur = Entry(section=section, topic=topic, chat_url=url, question=m.group(1).strip())
                lines = [f"Topic: {topic}", line]
            continue
        if m := _BULLET.match(line.strip()):
            close()
            t, link, text = m.groups()
            e = Entry(section=section, topic=t.strip(), chat_url=link, question=t.strip(), concept=text.strip(),
                      text=f"Topic: {t.strip()}\n{text.strip()}")
            e.verdict = "corrected" if re.search(r"\bcorrected\b", text, re.I) else "info"
            e.key = hashlib.sha256(f"{e.topic}|{e.question}".encode()).hexdigest()[:12]
            entries.append(e)
            continue
        if cur is not None:
            lines.append(line)
            if m := _FIELD.match(line.strip()):
                name, value = m.groups()
                last_field = "take" if name.startswith("Your take") else name.lower()
                setattr(cur, last_field, value.strip())
            elif line.strip() and last_field:
                setattr(cur, last_field, (getattr(cur, last_field) + " " + line.strip()).strip())
    close()
    return entries


def text_hash(e: Entry) -> str:
    return hashlib.sha256(e.text.encode()).hexdigest()[:12]


def new_entries(entries: list[Entry], done: dict[str, str] | None) -> list[Entry]:
    """Entries not yet carded, or edited since (`done` = entry key -> text hash, kept in the manifest)."""
    done = done or {}
    return [e for e in entries if done.get(e.key) != text_hash(e)]


def entry_source(e: Entry) -> str:
    """What the generator and critic see for one entry."""
    head = f"Chat recap entry. Topic: {e.topic}. Verdict class: {e.verdict}."
    if e.take:
        head += " The learner stated their own take before the clarification."
    return f"{head}\n\n{e.text}"


# ── Routing: which vault notes is an entry about? ─────────────────────────────

def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def _embed(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    async with httpx.AsyncClient(timeout=60) as client:
        for i in range(0, len(texts), 128):
            r = await client.post(EMBED_URL, headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
                                  json={"model": settings.recap_embedding_model, "input": texts[i:i + 128]})
            r.raise_for_status()
            out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    return out


def _note_summary(rel: str, text: str) -> str:
    m = _FM.match(text)
    body = text[m.end():] if m else text
    title = re.search(r"^title:\s*(.+)$", m.group(1), re.M).group(1) if m and re.search(r"^title:", m.group(1), re.M) else ""
    return f"{title or Path(rel).stem}\n{rel}\n{body[:1200]}"


async def note_vectors(root: Path, exclude: set[str]) -> dict[str, list[float]]:
    """Embeddings of every card-eligible note (title + opening), cached by content hash."""
    from .tools import vault_scan
    cache_path = data_dir() / "recap_note_embeddings.json"
    try:
        cache = json.loads(cache_path.read_text())
    except (OSError, json.JSONDecodeError):
        cache = {}
    if cache.get("_model") != settings.recap_embedding_model:
        cache = {"_model": settings.recap_embedding_model}
    todo, out = [], {}
    for rel, path in vault_scan.iter_notes(root, settings.echovault_scope or vault_scan.DEFAULT_SCOPE,
                                           exclude_paths=settings.echovault_exclude_paths):
        if rel in exclude:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if is_recap(text):
            continue
        sha = hashlib.sha256(text.encode()).hexdigest()[:16]
        hit = cache.get(rel)
        if hit and hit["sha"] == sha:
            out[rel] = hit["vec"]
        else:
            todo.append((rel, sha, _note_summary(rel, text)))
    if todo:
        vecs = await _embed([t for _, _, t in todo])
        for (rel, sha, _), v in zip(todo, vecs):
            cache[rel] = {"sha": sha, "vec": v}
            out[rel] = v
        cache_path.write_text(json.dumps(cache))
    return out


async def route(entries: list[Entry], root: Path, recap_path: str) -> dict[str, list[tuple[str, float]]]:
    """entry key -> [(note path, similarity)] for the closest notes above the threshold. {} on failure."""
    if not entries:
        return {}
    try:
        notes = await note_vectors(root, {recap_path})
        vecs = await _embed([f"{e.topic}\n{e.question}\n{e.concept[:400]}" for e in entries])
    except Exception as ex:  # noqa: BLE001 — routing only improves dedup; generation goes on without it
        logger.warning("recap routing unavailable: %s", ex)
        return {}
    out = {}
    for e, v in zip(entries, vecs):
        scored = sorted(((p, _cosine(v, nv)) for p, nv in notes.items()), key=lambda x: -x[1])
        out[e.key] = [(p, round(s, 3)) for p, s in scored[:settings.recap_route_top_k]
                      if s >= settings.recap_route_threshold]
    return out


# ── Prompt ────────────────────────────────────────────────────────────────────

RECAP_PROMPT_FALLBACK = """You are a flashcard generator working from a chat recap: a summary of questions a learner \
asked an AI tutor, each with the learner's own take (if they gave one), the concept, and a clarification \
saying whether their take was confirmed or corrected.

These questions are where the learner was unsure, so they are prime card material. Write cards that \
make the learner retrieve the corrected understanding, not the question as asked.

How to use each part:
- Corrected or partly corrected take: the learner held a specific misconception. Write one card that \
targets it directly — a true_false statement of the mistaken belief (correct answer False), or a \
"why is X not the case?" standard card — and, if the budget allows, one card on the correct mechanism.
- Refined: card the distinction that was sharpened (e.g. "deterministic vs stochastic policy, not \
value- vs policy-based").
- Confirmed: the learner already knew this. At most one card, on the most useful detail or warning \
that came with the confirmation, not on the thing they already said.
- No take, just an answer: one card on the key fact or mechanism.
- Speculation ("not stated", "likely", "a plausible guess"): no cards.

Card types: "multiple_choice" (exactly 4 options, one correct, distractors plausible and peer-level — \
the learner's own wrong take makes an ideal distractor), "true_false" (one claim; correct_answer \
"True" or "False"), "standard" (a written answer; for why/how questions the answer must give the reason).

Rules:
- The card budget is a ceiling. Fewer good cards beat padding.
- Cards must stand alone: name the concept (GRPO, LayerNorm, Mini-o3...) in the question. Never refer \
to "the chat", "the recap", "the learner" or "your take".
- Use only what the entry says; don't add facts from outside it.
- Skip small talk and tooling trivia (which argument name, which import path) unless the mistake \
itself is the point, as with torch.functional vs torch.nn.functional."""


def load_recap_prompt() -> tuple[str, str]:
    """(prompt text, version) from the registry (`echovault-recap-generator@production`), else the fallback."""
    from .prompt_registry import PromptNotFound, fetch_prompt
    for ref in (f"{RECAP_PROMPT_NAME}@production", RECAP_PROMPT_NAME):
        try:
            return fetch_prompt(ref)
        except PromptNotFound:
            continue
        except Exception as e:  # noqa: BLE001
            logger.warning("recap prompt not loaded from registry (%s); using fallback", e)
            break
    return RECAP_PROMPT_FALLBACK, "fallback"


def origin(e: Entry, routes: list[tuple[str, float]]) -> dict:
    return {"kind": RECAP_TYPE, "topic": e.topic, "question": e.question, "verdict": e.verdict,
            "chat_url": e.chat_url, "related_notes": [p for p, _ in routes], "entry": e.key}


def describe(entries: list[Entry]) -> dict:
    """Small summary for logs and job detail."""
    from collections import Counter
    return {"entries": len(entries), "budget": sum(e.budget for e in entries),
            "verdicts": dict(Counter(e.verdict for e in entries))}


__all__ = ["Entry", "split_entries", "new_entries", "is_recap", "route", "load_recap_prompt", "origin",
           "entry_source", "describe", "BUDGET", "asdict"]
