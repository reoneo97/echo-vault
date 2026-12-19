"""Guessability: can a model answer a card without the source?

"Too easy" was the commonest reason Reo rejected cards, and weak distractors are a big part of it. This
measures it directly. A model from a different family than the generator (settings.guess_model) answers
each multiple-choice or true/false card twice:
- blind: question and options only. A confident right answer means the card gives itself away
  (or tests general knowledge, not the note).
- with the source: picking a wrong option means two options are defensible (ambiguous card).

    python -m app.guessability labels            # does it track Reo's "too easy" rejects?
    python -m app.guessability staged [--session JOB_ID]
    python -m app.guessability ab PATH [PATH...] [--max-entries 12]   # distractor agent off vs on

Runs on the server (LLM calls), results logged to MLflow `echovault-cards-evals` and kept in
{data_dir}/evals/guess_runs/.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from .config import settings
from .paths import data_dir

logger = logging.getLogger(__name__)

CONFIDENT = 0.8
LETTERS = "ABCD"
SETTINGS = ModelSettings(temperature=0.0, max_tokens=8192)

BLIND_SYSTEM = """You are taking a flashcard quiz without any notes. For each question pick the answer you \
think is correct, using whatever you know and whatever you can infer from the options themselves. If \
you are unsure, still pick the most likely one. Then give your honest confidence from 0 to 1."""

OPTIONS_SYSTEM = """You are shown only the answer options of a multiple-choice flashcard; the question is \
hidden. Guess which option is the correct answer, using any cue you can find: which option is most \
specific, most carefully worded, longest, most "textbook", or least like the others. Then give your \
confidence from 0 to 1."""

SOURCE_SYSTEM = """Answer the flashcard using the source text provided. Pick the option the source \
supports. Then give your confidence from 0 to 1 that the source supports exactly that option and no other."""


class Guess(BaseModel):
    choice: Literal["A", "B", "C", "D", "True", "False"]
    confidence: float = Field(ge=0, le=1)


ANSWER_FORMAT = "\n\nReply with exactly two lines:\nAnswer: <letter, or True/False>\nConfidence: <0 to 1>"
_ANSWER = re.compile(r"answer\s*[:\-]\s*\**\s*(true|false|[abcd])\b", re.I)
_CONF = re.compile(r"confidence\s*[:\-]\s*\**\s*([01](?:\.\d+)?|\.\d+)", re.I)


def parse_guess(text: str) -> Guess | None:
    """Plain-text answers, so small models without reliable tool calls can be the solver."""
    a, c = _ANSWER.search(text or ""), _CONF.search(text or "")
    if not a:
        return None
    choice = a.group(1).capitalize() if a.group(1).lower() in ("true", "false") else a.group(1).upper()
    return Guess(choice=choice, confidence=min(1.0, float(c.group(1))) if c else 0.5)


_agents: dict[str, Agent] = {}


def _agent(system: str, model: str) -> Agent:
    from .utils.llm_retry import make_openrouter_model
    key = f"{model}|{system[:20]}"
    if key not in _agents:
        _agents[key] = Agent(make_openrouter_model(model, settings.openrouter_api_key),
                             system_prompt=system + ANSWER_FORMAT, output_type=str)
    return _agents[key]


def quizzable(card: dict) -> bool:
    if card.get("type") == "multiple_choice":
        return bool(card.get("options")) and card.get("correct_answer") in card["options"] and len(card["options"]) <= 4
    return card.get("type") == "true_false" and str(card.get("correct_answer", "")).lower() in ("true", "false")


def _quiz(card: dict, options_only: bool = False) -> tuple[str, str]:
    """(prompt, the right choice). Options are reshuffled so the stored order can't leak the answer."""
    if card["type"] == "true_false":
        return f"True or false?\n{card['question']}\nAnswer True or False.", str(card["correct_answer"]).capitalize()
    options = list(card["options"])
    random.Random(card["question"] + "|guess").shuffle(options)
    body = "\n".join(f"{LETTERS[i]}. {o}" for i, o in enumerate(options))
    stem = "(question hidden)" if options_only else card["question"]
    return f"{stem}\n{body}\nAnswer with the letter.", LETTERS[options.index(card["correct_answer"])]


async def guess(card: dict, source: str | None, sem: asyncio.Semaphore, options_only: bool = False) -> dict:
    from .utils.llm_retry import run_with_fallback
    if options_only and card["type"] != "multiple_choice":
        return {}
    prompt, right = _quiz(card, options_only)
    if source is not None:
        limit = settings.critic_source_chars
        prompt = f"Source:\n{source[:limit]}\n\nQuestion:\n{prompt}"
    async with sem:
        try:
            system = OPTIONS_SYSTEM if options_only else BLIND_SYSTEM if source is None else SOURCE_SYSTEM
            model = settings.guess_model if source is None else settings.ambiguity_model
            r = await run_with_fallback(_agent(system, model), prompt,
                                        fallback_model_ids=[], api_key=settings.openrouter_api_key,
                                        model_settings=SETTINGS)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)[:200]}
    parsed = parse_guess(r.output)
    if parsed is None:
        return {"error": f"unparsed: {r.output[:80]!r}"}
    return {"correct": parsed.choice == right, "confidence": parsed.confidence}


async def score_cards(cards: list[dict], sources: dict[str, str | None]) -> list[dict]:
    """Blind and with-source guesses for each quizzable card. `cards` need a "note" key for the source."""
    sem = asyncio.Semaphore(6)
    todo = [c for c in cards if quizzable(c)]
    blind = await asyncio.gather(*(guess(c, None, sem) for c in todo))
    src = await asyncio.gather(*(guess(c, sources.get(c.get("note", "")), sem) if sources.get(c.get("note", ""))
                                 else _none() for c in todo))
    opts = await asyncio.gather(*(guess(c, None, sem, options_only=True) for c in todo))
    return [{**c, "blind": b, "with_source": s, "options_only": o} for c, b, s, o in zip(todo, blind, src, opts)]


async def _none() -> dict:
    return {}


def summarize(results: list[dict]) -> dict:
    """Rates per card type. guessable = right without the source at confidence >= 0.8."""
    out = {}
    for kind in ("multiple_choice", "true_false"):
        rs = [r for r in results if r["type"] == kind and "correct" in r["blind"]]
        if not rs:
            continue
        src = [r for r in rs if "correct" in r["with_source"]]
        short = "mcq" if kind == "multiple_choice" else "tf"
        out[f"{short}_n"] = len(rs)
        out[f"{short}_blind_correct"] = sum(r["blind"]["correct"] for r in rs) / len(rs)
        out[f"{short}_guessable"] = sum(r["blind"]["correct"] and r["blind"]["confidence"] >= CONFIDENT for r in rs) / len(rs)
        if src:
            out[f"{short}_ambiguous"] = sum(not r["with_source"]["correct"] for r in src) / len(src)
        oo = [r for r in rs if "correct" in r.get("options_only", {})]
        if oo:  # chance is 0.25: above it, the options alone give the answer away
            out[f"{short}_options_only_correct"] = sum(r["options_only"]["correct"] for r in oo) / len(oo)
    out["errors"] = sum(1 for r in results if "error" in r["blind"])
    return out


def _guessable(r: dict) -> bool:
    return bool(r["blind"].get("correct")) and r["blind"].get("confidence", 0) >= CONFIDENT


def _read_note(path: str) -> str | None:
    from .notes import resolve_note
    try:
        return resolve_note(path).read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def _save_and_log(name: str, summary: dict, results: list[dict], params: dict) -> dict:
    runs = data_dir() / "evals" / "guess_runs"
    runs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (runs / f"{stamp}-{name}.json").write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
    from . import mlflow_rest
    from .experiments import EVAL_EXPERIMENT
    try:
        metrics = {k: v for k, v in summary.items() if isinstance(v, (int, float))}
        return mlflow_rest.log_run(EVAL_EXPERIMENT, f"guessability {name}",
                                   params={"eval": "guessability", "guess_model": settings.guess_model,
                                           "ambiguity_model": settings.ambiguity_model, **params},
                                   metrics=metrics, tags={"eval": "guessability", "mode": name},
                                   text_artifacts={"summary.json": summary})
    except Exception as e:  # noqa: BLE001
        logger.warning("MLflow logging failed: %s", e)
        return {}


# ── Modes ─────────────────────────────────────────────────────────────────────

async def run_labels() -> dict:
    """Guessability of the labelled Triage set, split by Reo's decision."""
    from .triage_eval import dataset_path, human_label
    rows = [json.loads(line) for line in dataset_path().read_text().splitlines() if line.strip()]
    cards = [{**r["card"], "note": r["note"], "label": human_label(r) or "note-level", "reasons": r["reasons"],
              "card_id": r["card_id"]} for r in rows]
    sources = {n: _read_note(n) for n in {c["note"] for c in cards}}
    results = await score_cards(cards, sources)
    summary = summarize(results)
    groups = {"too-easy rejects": [r for r in results if "too-easy" in r["reasons"]],
              "other rejects": [r for r in results if r["label"] == "bad" and "too-easy" not in r["reasons"]],
              "accepted": [r for r in results if r["label"] in ("good", "flawed")]}
    for name, rs in groups.items():
        rs = [r for r in rs if "correct" in r["blind"]]
        summary[f"guessable[{name}]"] = (sum(map(_guessable, rs)) / len(rs)) if rs else None
        summary[f"n[{name}]"] = len(rs)
        oo = [r for r in rs if "correct" in r.get("options_only", {})]
        summary[f"options_only[{name}]"] = (sum(r["options_only"]["correct"] for r in oo) / len(oo)) if oo else None
    summary["mlflow"] = _save_and_log("labels", {k: v for k, v in summary.items() if "[" not in k}
                                      | {k.replace("[", "_").replace("]", "").replace(" ", "_").replace("-", "_"): v
                                         for k, v in summary.items() if "[" in k and v is not None},
                                      results, {"source": "triage_labels"})
    return summary


async def run_staged(session: str | None) -> dict:
    from .staged_queue import load_staged
    from .tools.card_store import _store_path
    items = load_staged(_store_path())["pending"]
    if session:
        items = [i for i in items if i.get("session_id") == session]
    cards = [{**i, "note": i.get("source_note", "")} for i in items]
    sources = {n: _read_note(n) for n in {c["note"] for c in cards}}
    results = await score_cards(cards, sources)
    summary = summarize(results)
    summary["mlflow"] = _save_and_log("staged", summary, results, {"session": session or "all"})
    return summary


async def run_ab(paths: list[str], max_entries: int) -> dict:
    """Generate once per note (or recap entry), then compare the cards with and without the distractor agent.
    Same generator output in both arms, so the difference is the agent alone."""
    from . import recap
    from .agents.distractors import improve
    from .agents.generator import Variant, generate_cards
    from .agents.orchestrator import peer_concepts
    from .coverage import covered_cards
    from .notes import vault_root

    root = str(vault_root())
    jobs_: list[tuple[str, str, str, str, int, Variant | None]] = []  # (note, source, gen input, take, budget, variant)
    for path in paths:
        text = _read_note(path) or ""
        if recap.is_recap(text):
            ptext, version = recap.load_recap_prompt()
            v = Variant(f"{recap.RECAP_PROMPT_NAME}@production", version, ptext, settings.openrouter_model)
            entries = [e for e in recap.split_entries(text) if e.budget][:max_entries]
            jobs_ += [(path, e.text, recap.entry_source(e), e.take if e.verdict in ("corrected", "refined") else "",
                       e.budget, v) for e in entries]
        else:
            jobs_.append((path, text, text, "", settings.job_default_max_cards, None))

    sem = asyncio.Semaphore(settings.job_concurrency)
    stats: dict = {}

    async def one(note, source, gen_input, take, budget, variant):
        async with sem:
            covered = covered_cards(note, root)
            cards = await generate_cards(diff_content=gen_input, source_note=note, max_cards=budget,
                                         vault_path=root, variant=variant, covered=covered)
            old = settings.distractor_agent
            settings.distractor_agent = True
            try:
                after = await improve(cards, source, learner_take=take, peers=peer_concepts(covered), meta=stats)
            finally:
                settings.distractor_agent = old
            dump = lambda cs, arm: [{**c.model_dump(mode="json"), "note": note, "arm": arm, "source_text": source}  # noqa: E731
                                    for c in cs]
            return dump(cards, "off") + dump(after, "on")

    cards = [c for group in await asyncio.gather(*(one(*j) for j in jobs_)) for c in group]
    # The source for the with-source guess is the note, or the recap entry the card came from
    by_text = {}
    for c in cards:
        c["note"] = f"{c['note']}#{hash(c['source_text']) & 0xffffffff:x}"
        by_text[c["note"]] = c.pop("source_text")
    results = await score_cards(cards, by_text)
    summary = {}
    for arm in ("off", "on"):
        arm_cards = [c for c in cards if c["arm"] == arm]
        s = summarize([r for r in results if r["arm"] == arm])
        s["cards"] = len(arm_cards)
        s["mcq_share"] = sum(c["type"] == "multiple_choice" for c in arm_cards) / len(arm_cards) if arm_cards else 0
        summary[arm] = s
    summary["agent"] = stats
    flat = {f"{arm}_{k}": v for arm in ("off", "on") for k, v in summary[arm].items()} | stats
    summary["mlflow"] = _save_and_log("ab", flat, results, {"paths": ",".join(paths)[:250], "max_entries": max_entries,
                                                            "generator": settings.openrouter_model,
                                                            "distractor_model": settings.distractor_model or settings.openrouter_model})
    return summary


async def run_comparison(cid: str) -> dict:
    """Both arms of a blind comparison (comparisons.py): guess rates and giveaway counts per arm."""
    from .agents.giveaways import pattern_counts
    from .comparisons import load
    comp = load(cid)
    cards = []
    for n in comp["notes"]:
        for arm, run in (n.get("runs") or {}).items():
            for c in (run or {}).get("cards") or []:
                cards.append({**c, "note": n["path"], "arm": arm})
    sources = {n["path"]: n.get("content") or _read_note(n["path"]) for n in comp["notes"]}
    results = await score_cards(cards, sources)
    summary = {}
    for arm, cfg in comp["arms"].items():
        arm_cards = [c for c in cards if c["arm"] == arm]
        s = summarize([r for r in results if r["arm"] == arm]) | pattern_counts(arm_cards)
        s["prompt"] = cfg.get("pinned") or cfg.get("prompt")
        s["mcq_share"] = sum(c["type"] == "multiple_choice" for c in arm_cards) / len(arm_cards) if arm_cards else 0
        summary[arm] = s
    flat = {f"{arm}_{k}": v for arm, s in summary.items() for k, v in s.items() if isinstance(v, (int, float))}
    summary["mlflow"] = _save_and_log("comparison", flat, results, {"comparison": cid,
                                      **{f"arm_{a}": c.get("pinned") or c.get("prompt") for a, c in comp["arms"].items()}})
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m app.guessability")
    ap.add_argument("--guess-model", help="solver model (default settings.guess_model)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("labels", help="guessability of the labelled Triage set, by decision")
    st = sub.add_parser("staged", help="guessability of pending Triage cards")
    st.add_argument("--session", help="only cards from this job id")
    ab = sub.add_parser("ab", help="distractor agent off vs on, same generator output")
    ab.add_argument("paths", nargs="+")
    ab.add_argument("--max-entries", type=int, default=12, help="recap entries to use per recap")
    cp = sub.add_parser("comparison", help="score both arms of a blind comparison")
    cp.add_argument("id")
    args = ap.parse_args()
    if args.guess_model:
        settings.guess_model = args.guess_model
    if args.cmd == "labels":
        out = asyncio.run(run_labels())
    elif args.cmd == "staged":
        out = asyncio.run(run_staged(args.session))
    elif args.cmd == "comparison":
        out = asyncio.run(run_comparison(args.id))
    else:
        out = asyncio.run(run_ab(args.paths, args.max_entries))
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
