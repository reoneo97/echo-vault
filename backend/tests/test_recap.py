"""Chat recaps: parsing, verdict budgets, per-entry generation, only-new-entries on rerun."""
import json
from unittest.mock import AsyncMock, patch

import pytest

from app import jobs, recap
from app.schemas import FlashcardPair
from tests.test_server_jobs import run_job, vault  # noqa: F401 — fixture

RECAP = """---
type: chat-recap
title: ML review
tags: [ml, rl]
---

# ML review

Intro text that is not an entry.

---

## RL & post-training

### REINFORCE vs GRPO (14 Dec) · [chat](https://claude.ai/chat/abc)

**Q: Is REINFORCE just GRPO with a group size of 1?**
- *Your take:* REINFORCE = GRPO with G=1.
- *Concept:* GRPO's advantage is the reward minus the group mean.
- *Clarification:* **Corrected.** With G=1 every advantage is 0.

**Q: How do we set group_size?**
- *Concept:* G completions per prompt.
- *Clarification:* **Confirmed, with a warning.** Responses must be contiguous.

### CME-CAD (12 Dec) · [chat](https://claude.ai/chat/def)

**Q: For the buffer, do traces come from the teachers?**
- *Clarification:* **Unstated in the paper.** A plausible guess.

**Q: What is HSTU?**
- *Concept:* Generative recommender over a user's action sequence.
  Continued on a second line.

---

## Lighter ML chats

- **Molmo licensing (11 Dec)** · [chat](https://claude.ai/chat/ghi): you assumed the datasets were OK. Corrected: licences differ.

## Recurring patterns

- **On-policy vs off-policy** was the real explanation several times.
"""


def test_split_and_classify():
    es = recap.split_entries(RECAP)
    assert [(e.topic, e.verdict, e.budget) for e in es] == [
        ("REINFORCE vs GRPO (14 Dec)", "corrected", 2),
        ("REINFORCE vs GRPO (14 Dec)", "confirmed", 1),
        ("CME-CAD (12 Dec)", "unstated", 0),
        ("CME-CAD (12 Dec)", "info", 1),
        ("Molmo licensing (11 Dec)", "corrected", 2),
    ]
    first = es[0]
    assert first.chat_url == "https://claude.ai/chat/abc"
    assert first.take == "REINFORCE = GRPO with G=1."
    assert "Corrected" in first.clarification and "Topic: REINFORCE vs GRPO" in first.text
    assert es[3].concept.endswith("Continued on a second line.")
    assert len({e.key for e in es}) == len(es)
    assert recap.is_recap(RECAP) and not recap.is_recap("---\ntype: note\n---\nx")


@pytest.mark.parametrize("clar,take,want", [
    ("**Partly corrected.** x", "t", "corrected"),
    ("**First part corrected, second confirmed.** x", "t", "corrected"),
    ("**Refined.** x", "", "refined"),
    ("**Mostly right, with two fixes.** x", "t", "refined"),
    ("**Close, but a different goal.** x", "t", "refined"),
    ("**Not stated.** x", "", "unstated"),
    ("**No.** It needs tensors", "", "answered"),
    ("Entropy differs from the log-prob.", "", "info"),
    ("", "", "info"),
])
def test_classify(clar, take, want):
    assert recap.classify(clar, take) == want


def test_new_entries_tracks_edits():
    es = recap.split_entries(RECAP)
    done = {e.key: recap.text_hash(e) for e in es[:2]}
    assert [e.key for e in recap.new_entries(es, done)] == [e.key for e in es[2:]]
    edited = recap.split_entries(RECAP.replace("every advantage is 0", "every advantage is zero"))
    assert edited[0].key in {e.key for e in recap.new_entries(edited, done)}


def _cards(**kw):
    return [FlashcardPair(question=f"card {i} for {kw['diff_content'][:40]}", answer="a") for i in range(kw["max_cards"])]


@pytest.mark.anyio
async def test_recap_job_cards_each_entry_by_budget(vault, tmp_path):
    root, store = vault
    (root / "knowledge/chat-recaps").mkdir(parents=True)
    path = "knowledge/chat-recaps/review.md"
    (root / path).write_text(RECAP)
    routes = AsyncMock(return_value={})
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=_cards)) as rp, \
         patch.object(recap, "route", routes), \
         patch.object(recap, "load_recap_prompt", return_value=("RECAP PROMPT", "1")), \
         patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(paths=[path]), tmp_path)
    assert job.status == "done", job
    # 4 entries with a budget (the unstated one is skipped), no per-note cap: 2 + 1 + 1 + 2 cards
    assert rp.call_count == 4
    assert sorted(c.kwargs["max_cards"] for c in rp.call_args_list) == [1, 1, 2, 2]
    assert all(c.kwargs["variant"].prompt_text == "RECAP PROMPT" for c in rp.call_args_list)
    staged = json.loads((store / "staged_queue.json").read_text())["pending"]
    assert len(staged) == 6 and job.notes[0].cards == 6
    assert {s["origin"]["verdict"] for s in staged} == {"corrected", "confirmed", "info"}
    assert staged[0]["origin"]["chat_url"].startswith("https://claude.ai/chat/")
    manifest = json.loads((store / "manifest.json").read_text())[path]
    assert len(manifest["recap_entries"]) == 5  # the unstated entry is recorded too

    # Appending one entry later cards only that entry
    (root / path).write_text(RECAP.replace("## Recurring patterns", "- **New chat (19 Dec)** · [chat](https://claude.ai/chat/new): a new fact.\n\n## Recurring patterns"))
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=_cards)) as rp2, \
         patch.object(recap, "route", routes), \
         patch.object(recap, "load_recap_prompt", return_value=("RECAP PROMPT", "1")), \
         patch("mlflow.set_experiment"):
        job2 = await run_job(jobs.JobRequest(paths=[path]), tmp_path)
    assert job2.status == "done" and rp2.call_count == 1
    assert "New chat" in rp2.call_args.kwargs["diff_content"]
