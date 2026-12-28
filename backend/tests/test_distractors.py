"""Distractor agent (merge rules, no LLM) and guessability scoring."""
import asyncio

import pytest

from app import guessability as g
from app.agents import distractors as d
from app.config import settings
from app.schemas import CardType, FlashcardPair


def D(text, origin="near_miss", true=False):
    return d.Distractor(text=text, misconception=f"thinks {text}", why_wrong=f"{text} is wrong", origin=origin,
                        true_per_source=true)


WRITTEN = FlashcardPair(question="Why does GRPO with G=1 learn nothing?",
                        answer="The group mean equals the single reward, so every advantage is zero.",
                        explanation="Advantage is reward minus group mean.")
MCQ = FlashcardPair(type="multiple_choice", question="What does RMSNorm drop compared with LayerNorm?",
                    answer="Mean-centering and beta", options=["Mean-centering and beta", "Nothing", "Everything", "Joke"],
                    correct_answer="Mean-centering and beta")


def test_convert_written_card():
    s = d.DistractorSet(card_index=0, verdict="ok", correct_option="Every advantage is zero",
                        correct_rationale="Mean equals the reward.",
                        distractors=[D("Every advantage is one", "learner_take"), D("The KL term dominates"),
                                     D("The std division explodes")])
    out = d.apply(WRITTEN, s)
    assert out.type == CardType.multiple_choice and out.correct_answer == "Every advantage is zero"
    assert sorted(out.options) == sorted(["Every advantage is zero", "Every advantage is one",
                                          "The KL term dominates", "The std division explodes"])
    assert out.answer == WRITTEN.answer  # full written answer kept for after answering
    # rationales line up with the shuffled options
    for opt, why in zip(out.options, out.option_rationales):
        assert why == ("Mean equals the reward." if opt == out.correct_answer else f"{opt} is wrong")
    assert d.apply(WRITTEN, s).options == out.options  # stable shuffle


def test_mcq_keeps_its_correct_answer():
    s = d.DistractorSet(card_index=0, verdict="ok", correct_option="Re-centering (shortened)",
                        distractors=[D("The scale gamma and eps"), D("The epsilon and gamma"), D("Variance and the gamma")])
    out = d.apply(MCQ, s)
    assert out.correct_answer == "Mean-centering and beta" and "Joke" not in out.options


@pytest.mark.parametrize("ds", [
    [D("a"), D("b")],                                   # too few
    [D("a"), D("b"), D("c", true=True)],                # one is also correct per the source
    [D("a"), D("a "), D("b")],                          # duplicates
    [D("Every advantage is zero"), D("b"), D("c")],     # repeats the right answer
])
def test_unusable_sets(ds):
    s = d.DistractorSet(card_index=0, verdict="ok", correct_option="Every advantage is zero", distractors=ds)
    assert d.apply(WRITTEN, s) is None


def test_keep_as_written():
    assert d.apply(WRITTEN, d.DistractorSet(card_index=0, verdict="keep_as_written")) is None


def test_candidates(monkeypatch):
    long = FlashcardPair(question="Explain everything", answer="word " * 80)
    tf = FlashcardPair(type="true_false", question="X is Y.", answer="False", correct_answer="False")
    assert d.candidates([WRITTEN, MCQ, long, tf]) == [0, 1]


def test_improve_merges_and_counts(monkeypatch):
    monkeypatch.setattr(settings, "distractor_agent", True)
    seen = {}

    class R:
        output = d.DistractorResponse(sets=[
            d.DistractorSet(card_index=0, verdict="ok", correct_option="Every advantage is zero",
                            distractors=[D("Every advantage is one", "learner_take"), D("Every advantage is two"), D("Every advantage is three")]),
            d.DistractorSet(card_index=1, verdict="keep_as_written"),
        ])

    async def fake(agent, prompt, **kw):
        seen["prompt"] = prompt
        return R()

    monkeypatch.setattr(d, "run_with_fallback", fake)
    monkeypatch.setattr(d, "_agent", lambda: None)
    meta = {}
    out = asyncio.run(d.improve([WRITTEN, MCQ], "source text", learner_take="G=1 is REINFORCE",
                                peers=["DeepSeekMath GRPO"], meta=meta))
    assert out[0].type == CardType.multiple_choice and out[1] is MCQ
    assert meta["converted_to_mcq"] == 1 and meta["kept_as_written"] == 1 and meta["learner_take_used"] == 1
    assert "G=1 is REINFORCE" in seen["prompt"] and "- DeepSeekMath GRPO" in seen["prompt"]


def test_improve_never_blocks(monkeypatch):
    monkeypatch.setattr(settings, "distractor_agent", True)

    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(d, "run_with_fallback", boom)
    monkeypatch.setattr(d, "_agent", lambda: None)
    assert asyncio.run(d.improve([WRITTEN], "s")) == [WRITTEN]


def test_off_by_default_in_tests():
    assert asyncio.run(d.improve([WRITTEN, MCQ], "s")) == [WRITTEN, MCQ]


def test_quiz_and_summary():
    card = {"type": "multiple_choice", "question": "Q?", "options": ["a", "b", "c", "d"], "correct_answer": "c"}
    prompt, right = g._quiz(card)
    assert f"{right}. c" in prompt
    assert g._quiz({"type": "true_false", "question": "S.", "correct_answer": "false"})[1] == "False"
    assert not g.quizzable({"type": "multiple_choice", "options": ["a"], "correct_answer": "z"})
    results = [
        {"type": "multiple_choice", "blind": {"correct": True, "confidence": 0.9}, "with_source": {"correct": True}},
        {"type": "multiple_choice", "blind": {"correct": True, "confidence": 0.5}, "with_source": {"correct": False}},
        {"type": "multiple_choice", "blind": {"correct": False, "confidence": 0.9}, "with_source": {}},
        {"type": "true_false", "blind": {"error": "x"}, "with_source": {}},
    ]
    s = g.summarize(results)
    assert s["mcq_n"] == 3 and s["mcq_guessable"] == pytest.approx(1 / 3)
    assert s["mcq_blind_correct"] == pytest.approx(2 / 3) and s["mcq_ambiguous"] == 0.5 and s["errors"] == 1


def test_length_giveaway_dropped():
    s = d.DistractorSet(card_index=0, verdict="ok", correct_option="Every advantage is exactly zero because the mean equals the reward",
                        distractors=[D("It is one"), D("It is two"), D("It is three")])
    assert d.apply(WRITTEN, s) is None


def test_parse_guess():
    assert g.parse_guess("Answer: c\nConfidence: 0.85").choice == "C"
    assert g.parse_guess("**Answer:** False\nConfidence: .4").confidence == 0.4
    assert g.parse_guess("Answer: B").confidence == 0.5
    assert g.parse_guess("I think it's the second one") is None


from app.agents import giveaways as gv  # noqa: E402


@pytest.mark.parametrize("card,flag", [
    ({"type": "true_false", "question": "Multilingual-E5 is trained using only English text.", "correct_answer": "False"}, True),
    ({"type": "true_false", "question": "Low occupancy is always a performance bottleneck.", "correct_answer": "False"}, True),
    ({"type": "true_false", "question": "A prompt's G responses must be contiguous.", "correct_answer": "True"}, False),
    ({"type": "true_false", "question": "Raising occupancy is the main way to speed up a memory-bound kernel.", "correct_answer": "False"}, False),
    ({"type": "multiple_choice", "question": "Which of the following is NOT a benefit of DPO over PPO?"}, True),
    ({"type": "multiple_choice", "question": "Which benefit does DPO have over PPO?"}, False),
])
def test_giveaway_patterns(card, flag):
    assert (gv.giveaway(card) is not None) == flag


def test_giveaway_rewritten_as_mcq():
    tf = FlashcardPair(type="true_false", question="Multi-turn trajectories cannot be trained with SFT at all.",
                       answer="False. They can, with teacher forcing.", correct_answer="False")
    s = d.DistractorSet(card_index=0, verdict="ok", question="What limits SFT on multi-turn agent trajectories?",
                        correct_option="Off-policy data and exposure bias",
                        distractors=[D("Teacher forcing can't span turns", "learner_take"), D("Crops can't be made offline"),
                                     D("Loss can't skip observation tokens")])
    out = d.apply(tf, s)
    assert out.type == CardType.multiple_choice and out.question.startswith("What limits")
    assert out.answer == "Off-policy data and exposure bias" and gv.giveaway(out) is None
    # no new question, or a new question that is itself a NOT question -> unusable, the card gets dropped later
    assert d.apply(tf, s.model_copy(update={"question": ""})) is None
    assert d.apply(tf, s.model_copy(update={"question": "Which is NOT a limit of SFT?"})) is None
    assert d.candidates([tf]) == [0]


def test_leftover_giveaway_dropped():
    from app.agents import critic
    tf = FlashcardPair(type="true_false", question="LoRA is only a form of prompt tuning.", answer="False", correct_answer="False")
    kept, dropped = critic.mechanical_rejects([tf])
    assert kept == [] and dropped[0]["reason"] == "true/false hinging on an absolute word"


def test_pattern_counts():
    cards = [{"type": "multiple_choice", "question": "What is the main purpose of RoPE?"},
             {"type": "multiple_choice", "question": "Which is NOT true of RoPE?"},
             {"type": "true_false", "question": "RoPE only works for text.", "correct_answer": "False"}]
    assert gv.pattern_counts(cards) == {"cards": 3, "not_questions": 1, "absolute_false_tf": 1, "headline_questions": 1}
