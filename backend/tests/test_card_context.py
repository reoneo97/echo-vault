import json

import pytest

from app.card_context import load_context, save_context, to_explain_input, verify_excerpt
from app.schemas import CardType, FlashcardPair

NOTE = """# RoPE

RoPE applies a **rotation** to q and k. The dot product then depends only on the
relative offset (m - n).

Unlike additive embeddings, nothing is added to the token content."""


@pytest.mark.parametrize("excerpt", [
    "RoPE applies a rotation to q and k.",
    "The dot product then depends only on the relative offset (m - n).",  # spans a line break
    '"RoPE applies a rotation to q and k."',  # quoted
    "RoPE applies a rotation ... nothing is added to the token content.",  # elision, in order
])
def test_verify_excerpt_accepts_real_quotes(excerpt):
    assert verify_excerpt(excerpt, NOTE) == excerpt


@pytest.mark.parametrize("excerpt", [
    "RoPE adds a rotation to q and k.",  # paraphrase
    "nothing is added to the token content ... RoPE applies a rotation",  # out of order
    "", "...",
])
def test_verify_excerpt_rejects_paraphrase(excerpt):
    assert verify_excerpt(excerpt, NOTE) == ""


def test_misaligned_rationales_dropped_not_fatal():
    mcq = FlashcardPair(type=CardType.multiple_choice, question="Q", answer="A", options=["A", "B"],
                        correct_answer="A", explanation="why", option_rationales=["only one"])
    assert mcq.option_rationales is None and mcq.explanation == "why"
    tf = FlashcardPair(type=CardType.true_false, question="Q", answer="True", correct_answer="True",
                       option_rationales=["x", "y"])
    assert tf.option_rationales is None
    ok = FlashcardPair(type=CardType.multiple_choice, question="Q", answer="A", options=["A", "B"],
                       correct_answer="A", option_rationales=["yes", "no"])
    assert ok.option_rationales == ["yes", "no"]


def test_old_cards_without_context_still_parse():
    card = FlashcardPair(question="Q", answer="A")
    assert card.explanation == "" and card.source_excerpt == "" and card.option_rationales is None


def test_to_explain_input_handles_deck_and_staged_shapes():
    deck_mcq = {"id": "d1", "type": "mcq", "question": "Q", "answer": "B", "choices": ["A", "B"], "correctIndex": 1,
                "sourceNotePath": "n.md"}
    assert to_explain_input(deck_mcq) == {"id": "d1", "type": "multiple_choice", "question": "Q", "answer": "B",
                                          "options": ["A", "B"], "correct_answer": "B"}
    deck_tf = {"id": "d2", "type": "tf", "question": "Q", "answer": "x", "correctValue": False, "sourceNotePath": "n.md"}
    assert to_explain_input(deck_tf)["correct_answer"] == "False"
    staged = {"id": "s1", "type": "true_false", "question": "Q", "answer": "True", "correct_answer": "True",
              "source_note": "n.md", "generated_at": "x"}
    assert to_explain_input(staged) == {"id": "s1", "type": "true_false", "question": "Q", "answer": "True",
                                        "options": None, "correct_answer": "True"}


def test_context_sidecar_roundtrip_and_corrupt(tmp_path):
    assert load_context(tmp_path) == {}
    save_context(tmp_path, {"c1": {"explanation": "why"}})
    assert json.loads((tmp_path / "card_context.json").read_text())["version"] == 1
    assert load_context(tmp_path) == {"c1": {"explanation": "why"}}
    (tmp_path / "card_context.json").write_text("{")
    assert load_context(tmp_path) == {}


@pytest.mark.anyio
async def test_explain_cards_aligns_and_verifies(monkeypatch):
    from app.agents import explainer
    from app.agents.explainer import CardContext, CardToExplain, ExplainOutput, ExplainRequest

    class Result:
        output = ExplainOutput(cards=[
            CardContext(index=0, explanation="Rotation makes it relative.", option_rationales=["no", "yes"],
                        source_excerpt="RoPE applies a rotation to q and k."),
            CardContext(index=1, explanation="False because nothing is added.", option_rationales=["a", "b"],
                        source_excerpt="RoPE adds stuff."),  # fabricated quote
            CardContext(index=2, explanation="  "),  # empty → skipped
        ])

    async def fake_run(*_a, **_k):
        return Result()

    monkeypatch.setattr(explainer, "run_with_fallback", fake_run)
    out = await explainer.explain_cards(ExplainRequest(source_note="n.md", note_content=NOTE, cards=[
        CardToExplain(id="a", type="multiple_choice", question="Q", answer="B", options=["A", "B"], correct_answer="B"),
        CardToExplain(id="b", type="true_false", question="Q", answer="False", correct_answer="False"),
        CardToExplain(id="c", type="standard", question="Q", answer="A"),
    ]))
    by_id = {c.id: c for c in out.cards}
    assert set(by_id) == {"a", "b"}
    assert by_id["a"].option_rationales == ["no", "yes"] and by_id["a"].source_excerpt
    assert by_id["b"].option_rationales is None and by_id["b"].source_excerpt == ""
