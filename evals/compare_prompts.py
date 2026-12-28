"""A/B two flashcard-generator prompts on the same notes. Runs ON THE SERVER (LLM calls stay there).

For each note and each prompt, runs the real generator → critic pipeline, then:
  - scores every card with the registry judge prompt (echovault-card-judge), and
  - asks the judge, blind and in random order, which card set better captures what is worth
    remembering from the note (the thing the per-card rubric doesn't measure).

Writes one JSON file; log it to MLflow from the Mac with log_comparison.py.

    cd /srv/echovault/backend && set -a && . ../backend.env && set +a && \
      .venv/bin/python /tmp/prompt-ab/compare_prompts.py \
        --baseline /tmp/prompt-ab/baseline.txt --candidate /tmp/prompt-ab/candidate.txt \
        --notes /tmp/prompt-ab/notes --out /tmp/prompt-ab/result.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, "/srv/echovault/backend")
from app.agents.generator import generator_agent  # noqa: E402
from app.agents.orchestrator import run_pipeline  # noqa: E402
from app.config import settings  # noqa: E402
from app.openrouter import CARD_CONTEXT_PROMPT  # noqa: E402

JUDGE_MODEL = "deepseek/deepseek-v4.1-flash-1017"  # same as evals/judge.py
MLFLOW = settings.mlflow_tracking_uri.rstrip("/")
VAULT = "/srv/echovault/notes"


def registry_messages(name: str) -> list[dict]:
    r = httpx.get(f"{MLFLOW}/api/2.0/mlflow/registered-models/get", params={"name": name}, timeout=15)
    r.raise_for_status()
    v = max(r.json()["registered_model"]["latest_versions"], key=lambda v: int(v["version"]))
    tags = {t["key"]: t["value"] for t in v["tags"]}
    return json.loads(tags["mlflow.prompt.text"])


def fill(template: str, **kw: str) -> str:
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(kw.get(m.group(1), "")), template)


def choices_section(card: dict) -> str:
    opts = card.get("options") or []
    if not opts:
        return ""
    lines = "\n".join(f"    {'✓' if o == card.get('correct_answer') else '·'} {o}" for o in opts)
    return f"  Choices:\n{lines}\n"


async def chat(client: httpx.AsyncClient, messages: list[dict]) -> str:
    for attempt in range(3):
        try:
            r = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
                json={"model": JUDGE_MODEL, "messages": messages, "temperature": 0.1},
                timeout=90,
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(2)
    return ""


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {}


async def judge_card(client, judge_msgs, card: dict, source: str) -> dict:
    system = judge_msgs[0]["content"]
    user = fill(judge_msgs[-1]["content"], source=source[:6000], card_type=card["type"],
                question=card["question"], answer=card["answer"], choices_section=choices_section(card))
    try:
        return parse_json(await chat(client, [{"role": "system", "content": system}, {"role": "user", "content": user}]))
    except Exception as e:
        return {"error": str(e)}


PAIRWISE = """You are helping a learner decide which set of flashcards to study. Below is their note and two \
card sets generated from it. Judge which set better captures what is WORTH REMEMBERING from this note \
months from now: the main method or process and its structure, the reasons behind design choices, and key \
results — rather than bookkeeping trivia or things any practitioner already knows. Also consider whether the \
cards are correct and answerable on their own. Ignore the number of cards and the card format.

NOTE:
{note}

SET 1:
{a}

SET 2:
{b}

Respond with JSON only: {{"winner": "1" | "2" | "tie", "reason": "<two sentences>"}}"""


def render_set(cards: list[dict]) -> str:
    if not cards:
        return "(no cards)"
    out = []
    for i, c in enumerate(cards, 1):
        ans = c.get("correct_answer") if c["type"] == "multiple_choice" else c["answer"]
        out.append(f"{i}. [{c['type']}] {c['question']}\n   Answer: {ans}")
    return "\n".join(out)


async def generate(prompt: str, path: str, text: str, max_cards: int) -> tuple[list[dict], float, str | None]:
    generator_agent._system_prompts = (prompt + CARD_CONTEXT_PROMPT,)
    t0 = time.time()
    try:
        cards = await run_pipeline(diff_content=text, source_note=path, max_cards=max_cards,
                                   source_content=text, vault_path=VAULT, session_id="prompt-ab")
        return [c.model_dump(mode="json") for c in cards], time.time() - t0, None
    except Exception as e:
        return [], time.time() - t0, str(e)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--notes", type=Path, required=True, help="dir of .md files (names like dir__note.md)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-cards", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    prompts = {"baseline": args.baseline.read_text(), "candidate": args.candidate.read_text()}
    judge_msgs = registry_messages("echovault-card-judge")
    rng = random.Random(args.seed)
    notes = sorted(args.notes.glob("*.md"))
    result = {"model": settings.openrouter_model, "critic": settings.critic_model, "judge": JUDGE_MODEL,
              "max_cards": args.max_cards, "prompts": prompts, "notes": []}

    async with httpx.AsyncClient() as client:
        for note in notes:
            text = note.read_text()
            path = note.name.replace("__", "/")
            entry = {"note": path, "variants": {}}
            print(f"== {path}", flush=True)
            # sequential per prompt: the generator agent's prompt is swapped globally
            for name, prompt in prompts.items():
                cards, secs, err = await generate(prompt, path, text, args.max_cards)
                scores = await asyncio.gather(*(judge_card(client, judge_msgs, c, text) for c in cards))
                for c, s in zip(cards, scores):
                    c["judge"] = s
                entry["variants"][name] = {"cards": cards, "seconds": round(secs, 1), "error": err}
                print(f"   {name}: {len(cards)} cards in {secs:.0f}s{' ERROR ' + err if err else ''}", flush=True)

            base, cand = entry["variants"]["baseline"]["cards"], entry["variants"]["candidate"]["cards"]
            flip = rng.random() < 0.5
            a, b = (cand, base) if flip else (base, cand)
            try:
                verdict = parse_json(await chat(client, [{"role": "user", "content": PAIRWISE.format(
                    note=text[:8000], a=render_set(a), b=render_set(b))}]))
            except Exception as e:
                verdict = {"winner": "error", "reason": str(e)}
            w = verdict.get("winner")
            winner = "tie" if w == "tie" else ("candidate" if (w == "1") == flip else "baseline") if w in ("1", "2") else "error"
            entry["pairwise"] = {"winner": winner, "reason": verdict.get("reason", "")}
            print(f"   pairwise: {winner} — {verdict.get('reason', '')[:160]}", flush=True)
            result["notes"].append(entry)
            args.out.write_text(json.dumps(result, indent=1))  # keep partial results


if __name__ == "__main__":
    asyncio.run(main())
