"""Key-insight agent — makes sure every paper note has a card for the paper's core idea.

The generator writes cards on details (stage order, numbers, components) and can leave out the one thing
worth remembering a year later: what problem the paper solves and the idea that solves it (Mini-o3:
multi-turn RL for visual search, with over-turn masking so a 6-turn training cap still scales to 32
turns at test time). Reo, 2026-12-22: "for most of the papers we need to remember the key insight".

Runs once per paper note (frontmatter `type: paper`) after the normal pipeline, outside any live A/B arm
so both arms are compared on the same footing. It sees the whole note and the cards that already exist
for it; if one of them already captures the insight it writes nothing. Its card then goes through the
same mechanical checks and critic as every other card.
"""
from __future__ import annotations

import logging
import re

from pydantic import BaseModel, Field, model_validator
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from ..card_context import verify_excerpt
from ..config import settings
from ..schemas import CardType, FlashcardPair
from ..utils.llm_retry import make_openrouter_model, run_with_fallback

logger = logging.getLogger(__name__)

PROMPT_NAME = "echovault-paper-insight"
SETTINGS = ModelSettings(temperature=0.2, max_tokens=4096)
MAX_CARDS = 2

PROMPT_FALLBACK = """You write the key-insight flashcard for a research paper, from the learner's own \
notes on it. Other cards already test details; your card is the one the learner should still be able to \
answer in a year: what problem the paper tackles and the idea that solves it.

First write `insight`: 1-3 sentences in your own words with
1. the problem or limitation of prior work the paper addresses,
2. the paper's core idea: the specific mechanism, training recipe or finding, named concretely,
3. why it works or what it enables (the result that shows it).
Base it on the notes. If the notes cover several separate contributions, pick the one the paper is \
known for; write a second card only if there are two equally central, separable ideas.

Then check the "Existing cards" list. Set `already_covered` (and write no card) only if an existing card \
asks about the paper as a whole and its answer states both the problem and the core mechanism. A card on \
one component, one stage, one number, one ablation or one result does NOT count, even if it says "main", \
"key" or "primary" (e.g. "What is the main purpose of the RLHF stage?" does not cover InstructGPT's \
three-stage recipe). When in doubt, write the card: true duplicates are removed later.

Otherwise, before writing the card, fill in:
- `alternatives`: other real ways to solve the same problem that a learner could confuse with the \
paper's idea (prior methods it improves on, or obvious approaches), each in a few words at the same \
level as the paper's idea. Empty if there are none worth naming.
- `misconception`: one tempting but wrong belief about what the paper does or why it works, or "".
Then choose the card type from them:
- 3 or more alternatives: write "multiple_choice". The question states the problem ("How does ColBERT \
get token-level query-document matching while keeping retrieval cheap?"); the options are the paper's \
approach plus three alternatives, in parallel form and similar length.
- otherwise, a misconception: write "true_false", one claim, never false only because of an absolute \
word ("only", "always", "never"). Example: "DPO still trains an explicit reward model, but uses it \
offline instead of during RL." (False: the reward is implicit in the policy/reference log-ratio.)
- otherwise: write "standard" (written answer), e.g. "What problem does Mini-o3 tackle, and what is its \
key idea for solving it?"
Rules for every type:
- Name the paper in the question (its short name, e.g. "Mini-o3", "LLaVA"), never "this paper" or \
"the note". The question is only the question: no labels, levels or prefixes.
- The answer is the insight, specific. "Improves performance" or "a novel framework" is not an \
answer; name the mechanism ("RL over multi-turn tool use, masking rollouts that hit the turn cap so \
the policy isn't punished for long searches").
- explanation: 2-3 sentences on why the idea works or why it mattered, from the notes. For \
multiple_choice, add option_rationales: one sentence per option on why it is right or wrong.
- source_excerpt: 1-4 consecutive sentences copied VERBATIM from the notes that best support the answer.
- Use $...$ for math, as the notes do."""


class InsightResponse(BaseModel):
    insight: str = Field(..., description="The paper's key insight: problem, core idea, why it works.")
    already_covered: int | None = Field(None, description="Number of an existing card that already captures it.")
    alternatives: list[str] = Field(default_factory=list, description="Other real approaches to the same problem.")
    misconception: str = Field("", description="A tempting wrong belief about the paper, or empty.")
    cards: list[FlashcardPair] = Field(default_factory=list, description="0-2 key-insight cards, of whichever type tests the insight best.")

    @model_validator(mode="after")
    def _decide(self) -> "InsightResponse":
        # Seen on Mini-o3: an empty answer with neither. Raising makes pydantic-ai ask the model again.
        if not self.cards and self.already_covered is None:
            raise ValueError("write the key-insight card, or set already_covered to the existing card's number")
        # Haiku defaults to written cards even when it has named real alternatives; hold it to the rule
        if self.cards and len(self.alternatives) >= 3 and not any(c.type == CardType.multiple_choice for c in self.cards):
            raise ValueError("you listed 3+ alternatives: write the card as multiple_choice with the paper's "
                             "approach and three of them as options")
        return self


_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)


def _frontmatter(text: str) -> dict[str, str]:
    m = _FRONTMATTER.match(text)
    out: dict[str, str] = {}
    for line in (m.group(1).splitlines() if m else []):
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.split("#", 1)[0].strip().strip("\"'")
    return out


def is_paper(text: str) -> bool:
    return _frontmatter(text).get("type", "").lower() == "paper"


def paper_title(text: str, path: str) -> str:
    return _frontmatter(text).get("title") or path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ")


_prompt_cache: tuple[str, str] | None = None


def load_prompt() -> tuple[str, str]:
    """(prompt text, version) from the MLflow registry, else the built-in fallback."""
    global _prompt_cache
    if _prompt_cache is None:
        try:
            from ..prompt_registry import fetch_prompt
            _prompt_cache = fetch_prompt(f"{PROMPT_NAME}@production")
        except Exception as e:  # noqa: BLE001 — not registered yet, MLflow down
            logger.info("paper-insight prompt not in the registry (%s); using the built-in one", e)
            _prompt_cache = (PROMPT_FALLBACK, "fallback")
    return _prompt_cache


_agents: dict[str, Agent] = {}


def _agent() -> Agent:
    text, version = load_prompt()
    model = settings.paper_insight_model or settings.openrouter_model
    key = f"{model}|{version}"
    if key not in _agents:
        _agents[key] = Agent(make_openrouter_model(model, settings.openrouter_api_key),
                             system_prompt=text, output_type=InsightResponse,
                             output_retries=3)  # the type rule (InsightResponse._decide) sometimes needs a second try
    return _agents[key]


def _prompt(content: str, source_note: str, own: list[dict]) -> str:
    listed = "\n".join(f"{i + 1}. Q: {c['question']}\n   A: {c['answer'][:300]}" for i, c in enumerate(own)) or "(none)"
    return (f"Paper: {paper_title(content, source_note)}\nNote path: {source_note}\n\n"
            f"Existing cards from this paper:\n{listed}\n\n"
            f"Notes:\n{content[:settings.critic_source_chars]}")


async def insight_cards(content: str, source_note: str, covered: list[dict],
                        session_id: str = "", meta: dict | None = None) -> list[FlashcardPair]:
    """0-2 critic-approved key-insight cards for a paper note; [] if not a paper or already covered."""
    if not settings.paper_insight or not is_paper(content):
        return []
    from .critic import critique_cards, mechanical_rejects

    own = [c for c in covered if c.get("source") == source_note]
    try:
        result = await run_with_fallback(_agent(), _prompt(content, source_note, own), fallback_model_ids=[],
                                         api_key=settings.openrouter_api_key, model_settings=SETTINGS)
    except Exception as e:  # noqa: BLE001 — an extra card, never a blocker
        logger.warning("paper-insight agent failed for %s: %s", source_note, e)
        return []
    out = result.output
    stats = {"insight_covered": 0, "insight_written": 0, "insight_approved": 0}
    # A card the model wrote anyway wins over its own "covered" claim; the critic still drops real duplicates
    if not out.cards and out.already_covered is not None and 1 <= out.already_covered <= len(own):
        stats["insight_covered"] = 1
        logger.info("Key insight of %s already covered by: %.80r", source_note, own[out.already_covered - 1]["question"])
        cards: list[FlashcardPair] = []
    else:
        cards = list(out.cards[:MAX_CARDS])
        stats["insight_written"] = len(cards)
        # Multiple choice gets the distractor agent's wrong options (and giveaway rewrites), like any card
        from .distractors import improve as improve_distractors
        from .orchestrator import peer_concepts
        cards = await improve_distractors(cards, content, peers=peer_concepts(covered))
        cards, _ = mechanical_rejects(cards)
        cards = await critique_cards(cards, content, source_note, session_id=session_id, covered=covered)
        for c in cards:
            c.source_excerpt = verify_excerpt(c.source_excerpt, content)
        stats["insight_approved"] = len(cards)
    if meta is not None:
        meta.update(stats, insight=out.insight, alternatives=out.alternatives, misconception=out.misconception)
    logger.info("Paper insight for %s: %s", source_note, stats)
    return cards
