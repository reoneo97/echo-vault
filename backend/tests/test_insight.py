"""Key-insight cards for paper notes (agents/insight.py). No LLM calls: the agent and critic are faked."""
import asyncio
from types import SimpleNamespace

from app.agents import critic, insight
from app.config import settings
from app.schemas import FlashcardPair

PAPER = """---
type: paper
title: "Mini-o3: Scaling Up Reasoning Patterns and Interaction Turns for Visual Search"
tags:
  - multimodal
---
Mini-o3 trains a visual search agent with multi-turn RL. Over-turn masking keeps rollouts that hit the
turn cap from being penalized, so a policy trained with 6 turns keeps improving up to 32 turns.
"""
NOTE = PAPER.replace("type: paper", "type: note")
PATH = "knowledge/ml/deep-learning/Mini-o3.md"

CARD = FlashcardPair(
    question="What problem does Mini-o3 tackle, and what is its key idea for solving it?",
    answer="Deep multi-turn visual search: multi-turn RL with over-turn masking, so rollouts that hit the "
           "turn cap aren't penalized and a 6-turn training cap scales to 32 turns at test time.",
    explanation="Masking keeps long searches from being punished.",
    source_excerpt="Mini-o3 trains a visual search agent with multi-turn RL.",
)


def _fake_agent(monkeypatch, response):
    seen = {}

    async def fake(agent, prompt, **kw):
        seen["prompt"] = prompt
        return SimpleNamespace(output=response)

    monkeypatch.setattr(insight, "run_with_fallback", fake)
    monkeypatch.setattr(insight, "_agent", lambda: None)
    return seen


def _passthrough_critic(monkeypatch):
    async def approve(cards, *a, **kw):
        return list(cards)
    monkeypatch.setattr(critic, "critique_cards", approve)


def test_is_paper_and_title():
    assert insight.is_paper(PAPER)
    assert not insight.is_paper(NOTE)
    assert not insight.is_paper("no frontmatter at all")
    assert insight.paper_title(PAPER, PATH).startswith("Mini-o3: Scaling")
    assert insight.paper_title("---\ntype: paper\n---\nx", PATH) == "Mini o3"


def test_writes_insight_card(monkeypatch):
    monkeypatch.setattr(settings, "paper_insight", True)
    _passthrough_critic(monkeypatch)
    own = [{"question": "Which base model does Mini-o3 use?", "answer": "Qwen2.5-VL-7B", "source": PATH},
           {"question": "Unrelated", "answer": "x", "source": "knowledge/other.md"}]
    seen = _fake_agent(monkeypatch, insight.InsightResponse(insight="...", cards=[CARD]))
    meta: dict = {}
    out = asyncio.run(insight.insight_cards(PAPER, PATH, own, meta=meta))
    assert [c.question for c in out] == [CARD.question]
    assert "Which base model does Mini-o3 use?" in seen["prompt"]
    assert "Unrelated" not in seen["prompt"]  # only this paper's cards are offered as "already covered"
    assert meta["insight_approved"] == 1


def test_already_covered_writes_nothing(monkeypatch):
    monkeypatch.setattr(settings, "paper_insight", True)
    own = [{"question": CARD.question, "answer": CARD.answer, "source": PATH}]
    _fake_agent(monkeypatch, insight.InsightResponse(insight="...", already_covered=1))
    meta: dict = {}
    assert asyncio.run(insight.insight_cards(PAPER, PATH, own, meta=meta)) == []
    assert meta["insight_covered"] == 1


def test_skips_non_papers_keeps_any_card_type(monkeypatch):
    monkeypatch.setattr(settings, "paper_insight", True)
    _passthrough_critic(monkeypatch)
    _fake_agent(monkeypatch, insight.InsightResponse(insight="...", cards=[CARD]))
    assert asyncio.run(insight.insight_cards(NOTE, PATH, [])) == []
    tf = FlashcardPair(type="true_false", question="Mini-o3 uses over-turn masking.", answer="True",
                       options=["True", "False"], correct_answer="True")
    _fake_agent(monkeypatch, insight.InsightResponse(insight="...", cards=[tf]))
    assert [c.type for c in asyncio.run(insight.insight_cards(PAPER, PATH, []))] == ["true_false"]


def test_agent_failure_is_not_fatal(monkeypatch):
    monkeypatch.setattr(settings, "paper_insight", True)

    async def boom(*a, **kw):
        raise RuntimeError("provider down")
    monkeypatch.setattr(insight, "run_with_fallback", boom)
    monkeypatch.setattr(insight, "_agent", lambda: None)
    assert asyncio.run(insight.insight_cards(PAPER, PATH, [])) == []


def test_response_must_decide():
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        insight.InsightResponse(insight="...")


def test_three_alternatives_require_multiple_choice():
    import pytest
    from pydantic import ValidationError
    alts = ["single-vector dense", "cross-encoder", "sparse lexical"]
    with pytest.raises(ValidationError):
        insight.InsightResponse(insight="...", alternatives=alts, cards=[CARD])
    mcq = FlashcardPair(type="multiple_choice", question="How does ColBERT match tokens cheaply?",
                        answer="Late interaction", options=["Late interaction", *alts], correct_answer="Late interaction")
    assert insight.InsightResponse(insight="...", alternatives=alts, cards=[mcq]).cards == [mcq]
    assert insight.InsightResponse(insight="...", alternatives=alts[:2], cards=[CARD]).cards == [CARD]
