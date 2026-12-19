"""Distractor agent — writes the wrong options for multiple-choice cards.

The generator decides what to test; this agent, with a prompt about nothing else, writes the wrong
options. It sees what the generator doesn't weigh: the learner's own wrong take (chat recaps), near
misses, and peer concepts from related notes and covered cards. Runs between the generator and the
critic, once per note (or recap entry), on:
- multiple_choice cards: replaces their distractors (and option rationales);
- short-answer standard cards: converts them to multiple choice when three good distractors exist.
If it can't find three, the card stays as it was: a good written card beats a bad multiple choice.

Triage review 2026-12-19: weak distractors ("Replace SQL databases entirely") made cards guessable,
and easy cards were the biggest reason for rejects.
"""
from __future__ import annotations

import hashlib
import logging
import random
import re
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from ..config import settings
from ..schemas import CardType, FlashcardPair
from ..utils.llm_retry import make_openrouter_model, run_with_fallback
from .giveaways import giveaway

logger = logging.getLogger(__name__)

PROMPT_NAME = "echovault-distractor-writer"
SETTINGS = ModelSettings(temperature=0.4, max_tokens=6144)

PROMPT_FALLBACK = """You write the WRONG options for multiple-choice flashcards. For each card you get the \
question, its correct answer and explanation, the source it comes from, and related concepts. Your \
options are shown next to the correct answer, and a learner who half-understands the topic should find \
each one tempting. Weak, obviously wrong options make a card guessable, which is the main reason \
learners throw cards away, so this is the job that matters.

Each distractor must:
1. Be wrong according to the source. Check it against the whole source, including tables. If the \
source says it is also true, or it is arguably true, discard it. Set true_per_source honestly.
2. Represent a real misconception: say in `misconception` which specific confusion would make someone \
pick it. If you cannot name one, it is filler; discard it.
3. Match the correct answer in type, granularity, length and grammar. If the answer is a mechanism, \
every option is a mechanism; if it is a number, every option is a number in the same units. Length \
must not give the answer away: options within roughly 30% of each other's length.
4. Not be a superset, subset or partial version of the correct answer, and not overlap another option.

Where good distractors come from, best first:
- The learner's own take, when one is given: it is the mistake they actually made. Use it, reworded \
as an answer option (origin "learner_take").
- A near miss: the correct answer with one key detail changed — before vs after, dim=0 vs dim=1, the \
index vs the input, compute vs memory (origin "near_miss").
- Peer concepts: other techniques, components or values at the same level, from the related concepts \
or the source (origin "peer_concept").
- Common confusions in the field, e.g. BatchNorm vs LayerNorm statistics (origin "common_confusion").

Never use joke or absurd options, "all/none of the above", or options that are obviously wrong to \
someone who doesn't know the topic.

Don't let the form of the options give the answer away. A test-wise learner who can't see the question \
should not be able to pick the answer from the options alone:
- Same category: if the answer is a roughness parameter, every option is a roughness parameter (Rz, \
Rq, Rmax), not some other term that happens to appear in the source.
- Parallel structure: all four options vary along the same dimension(s). If the answer has two parts, \
build the four options from the combinations of part 1 right/wrong and part 2 right/wrong, so no \
option stands out as the "complete" one.
- No lone near-miss pair: if one distractor is the correct answer with one detail changed, the other \
two must be equally close variants. Otherwise the similar pair tells the learner the answer is one of them.
- Length and precision: the correct option must not be the longest, the most qualified or the most \
technical-sounding. Keep all four within about 20% of each other's length.
- Don't copy the source's wording into the correct option while paraphrasing the distractors: phrase \
all four in your own words, in the same register.

Cards marked REWRITE give their answer away by their wording (a "Which is NOT" question, or a \
true/false that is false only because of an absolute word like "only", "always" or "cannot"). For \
these, also write a new `question`: a direct multiple-choice question about the same fact, with no \
NOT/EXCEPT. For a true/false card, the correct option is the true fact, and the false statement's \
misconception — stated the way someone would actually believe it, without the absolute word — becomes \
one of the distractors. If you can't rewrite it well, return keep_as_written (the card is then dropped).

For each card return:
- verdict "ok" with exactly three distractors, or "keep_as_written" if you cannot find three that \
meet every rule above (common for long multi-part explanations; that is fine).
- correct_option: the correct answer as a single option, in the same style and length as your \
distractors, without changing its meaning. For a card that is already multiple choice, return its \
correct answer unchanged unless it is far longer than any sensible option.
- correct_rationale: one sentence on why it is right.
- why_wrong for each distractor: one sentence on why it is wrong, according to the source. The learner \
reads these after answering."""


class Distractor(BaseModel):
    text: str
    misconception: str = Field(description="the confusion that would make a learner pick this")
    why_wrong: str = Field(description="one sentence, per the source; shown to the learner after answering")
    origin: Literal["learner_take", "near_miss", "peer_concept", "common_confusion"]
    true_per_source: bool = Field(description="true if the source says (or implies) this is also correct")


class DistractorSet(BaseModel):
    card_index: int
    verdict: Literal["ok", "keep_as_written"]
    question: str = Field(default="", description="only for cards marked REWRITE: the new multiple-choice question")
    correct_option: str = ""
    correct_rationale: str = ""
    distractors: list[Distractor] = Field(default_factory=list)


class DistractorResponse(BaseModel):
    sets: list[DistractorSet]


_prompt_cache: tuple[str, str] | None = None
_agents: dict[str, Agent] = {}


def load_prompt() -> tuple[str, str]:
    """(text, version) of `echovault-distractor-writer@production`, else the fallback. Cached per process."""
    global _prompt_cache
    if _prompt_cache is None:
        from ..prompt_registry import PromptNotFound, fetch_prompt
        try:
            _prompt_cache = fetch_prompt(f"{PROMPT_NAME}@production")
        except PromptNotFound:
            _prompt_cache = (PROMPT_FALLBACK, "fallback")
        except Exception as e:  # noqa: BLE001
            logger.warning("distractor prompt not loaded from registry (%s); using fallback", e)
            _prompt_cache = (PROMPT_FALLBACK, "fallback")
    return _prompt_cache


def _agent() -> Agent:
    model = settings.distractor_model or settings.openrouter_model
    text, _ = load_prompt()
    key = f"{model}|{hashlib.sha256(text.encode()).hexdigest()[:8]}"
    if key not in _agents:
        _agents[key] = Agent(make_openrouter_model(model, settings.openrouter_api_key),
                             system_prompt=text, output_type=DistractorResponse)
    return _agents[key]


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def candidates(cards: list[FlashcardPair]) -> list[int]:
    """Indices worth sending: every multiple choice, standard cards with a short answer, and giveaway
    true/false cards (to be rewritten as multiple choice)."""
    out = []
    for i, c in enumerate(cards):
        if c.type == CardType.multiple_choice or giveaway(c):
            out.append(i)
        elif c.type == CardType.standard and len(c.answer.split()) <= settings.distractor_max_answer_words:
            out.append(i)
    return out


def _prompt(cards: list[FlashcardPair], idx: list[int], source: str, learner_take: str, peers: list[str]) -> str:
    parts = []
    for i in idx:
        c = cards[i]
        flag = giveaway(c)
        lines = [f"Card {i} (currently {c.type.value}){' — REWRITE: ' + flag if flag else ''}:", f"  Question: {c.question}"]
        if c.type == CardType.true_false:
            lines.append(f"  This statement is {c.correct_answer}.")
        elif c.type == CardType.multiple_choice:
            lines += [f"  Correct answer: {c.correct_answer}", f"  Current options (replace the wrong ones): {c.options}"]
        else:
            lines.append(f"  Correct answer: {c.answer}")
        if c.explanation:
            lines.append(f"  Explanation: {c.explanation}")
        parts.append("\n".join(lines))
    limit = settings.critic_source_chars
    src = source if len(source) <= limit else source[:limit] + "\n[... truncated]"
    out = f"Source:\n{src}\n\n"
    if learner_take:
        out += f"The learner's own (mistaken or incomplete) take on this topic: {learner_take}\n\n"
    if peers:
        out += "Related concepts (from the learner's other notes and cards):\n" + "\n".join(f"- {p}" for p in peers) + "\n\n"
    return out + "Cards:\n\n" + "\n\n".join(parts) + f"\n\nReturn one set per card index ({', '.join(map(str, idx))})."


def apply(card: FlashcardPair, s: DistractorSet) -> FlashcardPair | None:
    """The card as multiple choice with the agent's distractors, or None if the set isn't usable."""
    if s.verdict != "ok":
        return None
    rewrite = giveaway(card) is not None  # a giveaway card gets a new question too
    if rewrite and (not s.question.strip() or giveaway({"type": "multiple_choice", "question": s.question})):
        return None
    was_mcq = card.type == CardType.multiple_choice and not rewrite
    correct = (card.correct_answer if was_mcq and card.correct_answer else s.correct_option).strip()
    if not correct:
        return None
    seen, picked = {_norm(correct)}, []
    for d in s.distractors:
        key = _norm(d.text)
        if d.true_per_source or not key or key in seen:
            continue
        seen.add(key)
        picked.append(d)
    if len(picked) < 3:
        return None
    picked = picked[:3]
    # Length giveaway (the commonest tell in the first A/B): the right answer clearly the longest
    if len(correct) > settings.distractor_max_length_ratio * max(len(d.text) for d in picked):
        logger.info("distractor set dropped: correct option is the longest by far (%r)", correct[:60])
        return None
    rationale = {_norm(correct): s.correct_rationale or "Correct."} | {_norm(d.text): d.why_wrong for d in picked}
    options = [correct] + [d.text.strip() for d in picked]
    random.Random(card.question).shuffle(options)  # stable per card, so the right answer isn't always first
    try:
        return FlashcardPair(**{
            **card.model_dump(),
            "type": CardType.multiple_choice,
            "question": s.question.strip() if rewrite else card.question,
            "options": options,
            "correct_answer": correct,
            # A converted written card keeps its full answer (shown after answering); MCQs keep theirs.
            # A rewritten true/false card's "False. ..." answer no longer fits: use the correct option.
            "answer": correct if card.type == CardType.true_false else (card.answer or correct),
            "option_rationales": [rationale[_norm(o)] for o in options],
        })
    except Exception as e:  # noqa: BLE001
        logger.info("distractor set rejected by schema: %s", e)
        return None


async def improve(cards: list[FlashcardPair], source: str, *, learner_take: str = "",
                  peers: list[str] | None = None, meta: dict | None = None) -> list[FlashcardPair]:
    """Cards with agent-written distractors where that worked; everything else unchanged."""
    idx = candidates(cards) if settings.distractor_agent else []
    if not idx:
        return list(cards)
    try:
        result = await run_with_fallback(
            _agent(), _prompt(cards, idx, source, learner_take, (peers or [])[:40]),
            fallback_model_ids=[], api_key=settings.openrouter_api_key, model_settings=SETTINGS,
        )
    except Exception as e:  # noqa: BLE001 — distractors are an improvement, never a blocker
        logger.warning("distractor agent failed; keeping generator options: %s", e)
        return list(cards)
    out = list(cards)
    stats = {"distractor_candidates": len(idx), "mcq_replaced": 0, "converted_to_mcq": 0, "giveaways_rewritten": 0,
             "kept_as_written": 0, "learner_take_used": 0}
    for s in result.output.sets:
        if s.card_index not in idx:
            continue
        new = apply(cards[s.card_index], s)
        if new is None:
            stats["kept_as_written"] += 1
            continue
        old = cards[s.card_index]
        stats["giveaways_rewritten" if giveaway(old) else
              "mcq_replaced" if old.type == CardType.multiple_choice else "converted_to_mcq"] += 1
        stats["learner_take_used"] += any(d.origin == "learner_take" for d in s.distractors)
        out[s.card_index] = new
    if meta is not None:
        for k, v in stats.items():
            meta[k] = meta.get(k, 0) + v
    logger.info("Distractors: %s", stats)
    return out
