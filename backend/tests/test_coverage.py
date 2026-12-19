"""Coverage list, copy filter, mechanical rejects, critic prompt and the frontmatter opt-out (2026-12-19)."""
import asyncio
import json

from app import coverage
from app.agents import critic
from app.schemas import FlashcardPair
from app.tools.vault_scan import note_eligibility


def _store(tmp_path):
    deck = {"cards": [
        {"id": "d1", "type": "mcq", "question": "What does DPO skip?", "choices": ["A reward model", "SFT"],
         "correctIndex": 0, "sourceNotePath": "knowledge/ml/rl/DPO-vs-PPO.md"},
        {"id": "d2", "type": "tf", "question": "HNSW is cache friendly.", "correctValue": False,
         "sourceNotePath": "knowledge/ml/recsys/HNSW.md"},
    ]}
    staged = {"version": 1, "pending": [
        {"id": "s1", "question": "Why is GRPO cheaper than PPO?", "answer": "No value model",
         "source_note": "knowledge/ml/rl/reinforcement-learning.md"},
        {"id": "s2", "question": "Deep in a subfolder", "answer": "x", "source_note": "knowledge/ml/rl/sub/x.md"},
    ]}
    (tmp_path / "flashcards.json").write_text(json.dumps(deck))
    (tmp_path / "staged_queue.json").write_text(json.dumps(staged))
    return tmp_path


def test_covered_cards_this_note_and_folder(tmp_path):
    got = coverage.covered_cards("knowledge/ml/rl/DeepSeekMath-GRPO.md", store=_store(tmp_path))
    qs = [c["question"] for c in got]
    # Same folder (deck + pending) yes; other folders and sub-folders no
    assert qs == ["What does DPO skip?", "Why is GRPO cheaper than PPO?"]
    assert got[0]["answer"] == "A reward model"


def test_own_note_ranks_first(tmp_path):
    got = coverage.covered_cards("knowledge/ml/rl/reinforcement-learning.md", store=_store(tmp_path))
    assert got[0]["question"] == "Why is GRPO cheaper than PPO?" and got[0]["rank"] == 0


def test_coverage_prompt():
    assert coverage.coverage_prompt([]) == ""
    text = coverage.coverage_prompt([{"question": "Q1?", "answer": "A1", "source": "n.md", "rank": 0}])
    assert "Do NOT write cards that test the same fact" in text and "- Q1? → A1" in text


def _card(q, a="x", **kw):
    return FlashcardPair(question=q, answer=a, **kw)


def test_drop_near_verbatim_keeps_rewordings():
    covered = [{"question": "What is the core difference between DPO and PPO?", "answer": "DPO skips the reward model"}]
    copy = _card("What is the core difference between DPO and PPO?", "DPO skips the reward model")
    reworded = _card("Which method trains directly on preference pairs?", "DPO")
    kept, dropped = coverage.drop_near_verbatim([copy, reworded], covered)
    assert kept == [reworded] and dropped[0]["duplicate_of"] == covered[0]["question"]


def test_drop_near_verbatim_within_batch():
    a, b = _card("How does HNSW search descend layers?", "greedy"), _card("How does HNSW search descend layers?", "greedy")
    kept, dropped = coverage.drop_near_verbatim([a, b], [])
    assert kept == [a] and len(dropped) == 1


def test_mechanical_rejects():
    meta = _card("The note describes PPO as having fewer moving parts than DPO.", "False",
                 type="true_false", correct_answer="False")
    fine = _card("What is the text-embedding model used for dedup?", "x")
    dup_opts = _card("Pick one", "A", type="multiple_choice", options=["A", "a ", "B", "C"], correct_answer="A")
    kept, dropped = critic.mechanical_rejects([meta, fine, dup_opts])
    assert kept == [fine]
    assert [d["reason"] for d in dropped] == ["refers to the note instead of the subject", "duplicate options"]


def test_critic_sees_whole_note_and_covered(monkeypatch):
    seen = {}

    class Out:
        verdicts = []

    class Result:
        output = Out()

        def usage(self):
            class U:
                request_tokens = response_tokens = total_tokens = 0
            return U()

    async def fake_run(agent, prompt, **kw):
        seen["prompt"] = prompt
        return Result()

    monkeypatch.setattr(critic, "run_with_fallback", fake_run)
    note = "intro " * 1000 + "| Orientation | Yes |"  # the table sits past the old 3000-char cut
    asyncio.run(critic.critique_cards([_card("Q?", "A")], note, "n.md",
                                      covered=[{"question": "Old Q?", "answer": "Old A"}]))
    assert "| Orientation | Yes |" in seen["prompt"]
    assert "- Old Q? → Old A" in seen["prompt"]


def test_frontmatter_opt_out():
    body = "word " * 100
    assert note_eligibility(f"---\nflashcards: false\n---\n{body}") == "flashcards: false"
    assert note_eligibility(f"---\nflashcards: no # rough\n---\n{body}") == "flashcards: false"
    assert note_eligibility(f"---\nflashcards: true\n---\n{body}") is None


def test_true_false_open_question_rejected():
    tf = lambda q: _card(q, "False", type="true_false", correct_answer="False")  # noqa: E731
    bad = [tf("Under what circumstances should the decoding temperature differ from training?"),
           tf("Why does Hermes Agent cap recursion depth for child agents?"),
           tf("True or false: How are thread-blocks mapped in the Triton softmax example?")]
    good = [tf("True or false: whether ε-greedy suits a policy depends on it being value-based."),
            tf("Does KV scatter require multiple devices to work?")]
    kept, dropped = critic.mechanical_rejects(bad + good)
    assert kept == good and len(dropped) == 3


def test_meta_reference_variants():
    for q in ["In the note's table, which method uses a verifier reward?", "What is the stated gap for the DeepSeekMath-GRPO note?",
              "In the RL framing of this hub, which concept is the policy?"]:
        assert critic._META_REF.search(q), q
    for q in ["What do release-notes tools do?", "Which text-embedding model is used?"]:
        assert not critic._META_REF.search(q), q
