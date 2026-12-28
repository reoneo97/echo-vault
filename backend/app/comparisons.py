"""Blind side-by-side comparison of two generator variants on a handful of notes.

A "compare" job runs both arms on each picked note (whole note, nothing staged, no manifest
update), then asks the LLM judge — blind, same left/right order the human sees — which set is
better. The web UI shows each note with the two sets as "Run 1" / "Run 2". Which arm is Run 1 is
shuffled per note so neither position nor a run's style on an earlier note gives it away. Model,
prompt, timings and the judge's verdict stay hidden until the comparison is revealed; voting
closes then, and the results go to MLflow (one run per arm).

File: {data_dir}/comparisons/<id>.json (id = the job id). Only this process writes it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .config import settings
from .experiments import ARMS, EVAL_EXPERIMENT
from .paths import data_dir

logger = logging.getLogger(__name__)

MAX_COMPARE_NOTES = 10
NOTE_CHARS_FOR_JUDGE = 8000
CARD_FIELDS = ("type", "question", "answer", "options", "correct_answer", "explanation",
               "option_rationales", "source_excerpt")
_lock = threading.Lock()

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
{b}"""


class PairVerdict(BaseModel):
    winner: Literal["1", "2", "tie"]
    reason: str = Field(description="two sentences")


class Vote(BaseModel):
    winner: Literal["1", "2", "tie"]
    keep: dict[Literal["1", "2"], list[bool]] = Field(default_factory=dict)  # per card: would I accept it?
    comment: str = Field("", max_length=2000)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _dir() -> Path:
    return data_dir() / "comparisons"


def _file(cid: str) -> Path:
    if not cid.isalnum():
        raise FileNotFoundError(cid)
    return _dir() / f"{cid}.json"


def load(cid: str) -> dict:
    return json.loads(_file(cid).read_text())


def _save(comp: dict) -> None:
    p = _file(comp["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(comp, indent=1, ensure_ascii=False))
    os.replace(tmp, p)


def update(cid: str, fn) -> dict:
    with _lock:
        comp = load(cid)
        fn(comp)
        _save(comp)
        return comp


def create(cid: str, name: str, paths: list[str], arms: dict, max_cards: int) -> dict:
    rng = random.Random(cid)
    comp = {
        "id": cid, "name": name or f"Comparison {datetime.now().strftime('%d %b %H:%M')}",
        "created_at": _now(), "status": "queued", "max_cards": max_cards, "arms": arms,
        "notes": [{"path": p, "content": "", "status": "queued", "detail": "",
                   "order": rng.sample(list(ARMS), 2), "runs": {}, "judge": None, "vote": None} for p in paths],
        "revealed_at": None, "mlflow_runs": {},
    }
    with _lock:
        _save(comp)
    return comp


# ── Running ──────────────────────────────────────────────────────────────────

def _render_set(cards: list[dict]) -> str:
    if not cards:
        return "(no cards)"
    out = []
    for i, c in enumerate(cards, 1):
        ans = c.get("correct_answer") if c.get("type") == "multiple_choice" else c.get("answer")
        out.append(f"{i}. [{c.get('type')}] {c.get('question')}\n   Answer: {ans}")
    return "\n".join(out)


_judge_agent = None


async def _judge(note: str, set1: list[dict], set2: list[dict]) -> dict:
    global _judge_agent
    from pydantic_ai import Agent
    from pydantic_ai.settings import ModelSettings
    from .utils.llm_retry import make_openrouter_model
    if _judge_agent is None:
        _judge_agent = Agent(make_openrouter_model(settings.judge_model, settings.openrouter_api_key),
                             output_type=PairVerdict, model_settings=ModelSettings(temperature=0.1, max_tokens=8192))
    prompt = PAIRWISE.format(note=note[:NOTE_CHARS_FOR_JUDGE], a=_render_set(set1), b=_render_set(set2))
    res = await asyncio.wait_for(_judge_agent.run(prompt), timeout=settings.llm_timeout_seconds)
    return res.output.model_dump()


async def run_compare(job, mgr) -> None:
    import mlflow
    from . import experiments
    from .agents.orchestrator import run_pipeline
    from .jobs import generate_with_retry
    from .notes import frontmatter_tags, resolve_images, resolve_note, vault_root

    cid = job.id
    comp = update(cid, lambda c: c.update(status="running"))
    variants = {label: await asyncio.to_thread(experiments.variant, arm) for label, arm in comp["arms"].items()}
    mlflow.set_experiment(EVAL_EXPERIMENT)
    root = vault_root()
    sem = asyncio.Semaphore(settings.job_concurrency)

    async def one(i: int, progress) -> None:
        async with sem:
            if job.cancel_requested:
                progress.status = "cancelled"
                update(cid, lambda c: c["notes"][i].update(status="cancelled"))
                return
            path = resolve_note(progress.path)
            if not path.is_file():
                progress.status, progress.detail = "failed", "note not found on the server"
                update(cid, lambda c: c["notes"][i].update(status="failed", detail=progress.detail))
                return
            content = path.read_text(encoding="utf-8", errors="replace")
            progress.status = "running"
            update(cid, lambda c: c["notes"][i].update(status="running", content=content))
            mgr.save()
            images = resolve_images(content, path)
            tags = frontmatter_tags(content)

            async def arm(label: str) -> dict:
                meta: dict = {}
                t0 = time.monotonic()
                try:
                    cards = await generate_with_retry(lambda: run_pipeline(
                        diff_content=content, source_note=progress.path, max_cards=comp["max_cards"],
                        images=images or None, tags=tags, vault_path=str(root), session_id=cid,
                        variant=variants[label], meta=meta), progress.path)
                    out = [{k: v for k, v in c.model_dump().items() if k in CARD_FIELDS} for c in cards]
                    return {"cards": out, "seconds": round(time.monotonic() - t0, 1), **meta, "error": ""}
                except Exception as e:  # noqa: BLE001
                    logger.error("compare %s: arm %s failed on %s: %s", cid, label, progress.path, e)
                    return {"cards": [], "seconds": round(time.monotonic() - t0, 1), **meta,
                            "error": str(e)[:300] or type(e).__name__}

            results = dict(zip(ARMS, await asyncio.gather(*(arm(a) for a in ARMS))))
            order = comp["notes"][i]["order"]
            judge = None
            if not any(r["error"] for r in results.values()):
                try:
                    v = await _judge(content, results[order[0]]["cards"], results[order[1]]["cards"])
                    side = v["winner"]
                    judge = {"winner": "tie" if side == "tie" else order[int(side) - 1], "reason": v["reason"]}
                except Exception as e:  # noqa: BLE001
                    judge = {"winner": "error", "reason": str(e)[:300]}
            failed = all(r["error"] for r in results.values())
            progress.status = "failed" if failed else "done"
            progress.cards = sum(len(r["cards"]) for r in results.values())
            progress.detail = "; ".join(f"{a}: {r['error']}" for a, r in results.items() if r["error"])[:300]
            update(cid, lambda c: c["notes"][i].update(status=progress.status, detail=progress.detail,
                                                       runs=results, judge=judge))
            job.total_cards += progress.cards
            mgr.save()

    try:
        await asyncio.gather(*(one(i, n) for i, n in enumerate(job.notes)))
    finally:
        final = "cancelled" if job.cancel_requested else "done"
        update(cid, lambda c: c.update(status=final))


# ── Views ────────────────────────────────────────────────────────────────────

def _status(comp: dict) -> str:
    """A queued/running comparison whose job isn't alive any more was interrupted by a restart."""
    if comp["status"] in ("queued", "running"):
        from .jobs import ACTIVE_STATUSES, get_manager
        job = get_manager().jobs.get(comp["id"])
        if job is None or job.status not in ACTIVE_STATUSES:
            return "interrupted"
    return comp["status"]


def blind_view(comp: dict) -> dict:
    """What the UI may see. Before reveal: no arm names, models, prompts, timings or judge verdicts."""
    revealed = bool(comp.get("revealed_at"))
    notes = []
    for n in comp["notes"]:
        runs = {}
        for side, label in zip(("1", "2"), n["order"]):
            r = n["runs"].get(label)
            runs[side] = None if r is None else {"cards": r["cards"], "error": bool(r["error"])}
            if revealed and r is not None:
                runs[side].update(arm=label, seconds=r.get("seconds"), model_used=r.get("model_used", ""),
                                  input_tokens=r.get("input_tokens"), output_tokens=r.get("output_tokens"),
                                  generated=r.get("generated"), approved=r.get("approved"), error_text=r["error"])
        view = {"path": n["path"], "content": n["content"], "status": n["status"], "runs": runs, "vote": n["vote"]}
        if revealed:
            view["order"] = n["order"]
            j = n.get("judge")
            view["judge"] = None if j is None else {
                "winner": j["winner"] if j["winner"] in ("tie", "error") else str(n["order"].index(j["winner"]) + 1),
                "reason": j["reason"]}
        notes.append(view)
    out = {"id": comp["id"], "name": comp["name"], "created_at": comp["created_at"], "status": _status(comp),
           "max_cards": comp["max_cards"], "revealed_at": comp.get("revealed_at"), "notes": notes}
    if revealed:
        out["arms"] = comp["arms"]
        out["summary"] = summary(comp)
        out["mlflow_runs"] = comp.get("mlflow_runs", {})
    return out


def list_view() -> list[dict]:
    out = []
    for p in sorted(_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        try:
            c = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        out.append({"id": c["id"], "name": c["name"], "created_at": c["created_at"], "status": _status(c),
                    "notes": len(c["notes"]), "voted": sum(1 for n in c["notes"] if n.get("vote")),
                    "revealed_at": c.get("revealed_at")})
    return out


def summary(comp: dict) -> dict:
    """Per-arm results over the notes both arms finished."""
    s = {a: {"human_wins": 0, "judge_wins": 0, "cards": 0, "kept": 0, "shown": 0, "seconds": 0.0,
             "input_tokens": 0, "output_tokens": 0, "errors": 0, "notes": 0} for a in ARMS}
    ties = judge_ties = voted = agree = judged_and_voted = 0
    for n in comp["notes"]:
        if len(n["runs"]) < 2:
            continue
        for a in ARMS:
            r = n["runs"][a]
            s[a]["notes"] += 1
            s[a]["cards"] += len(r["cards"])
            s[a]["seconds"] += r.get("seconds") or 0
            s[a]["input_tokens"] += r.get("input_tokens") or 0
            s[a]["output_tokens"] += r.get("output_tokens") or 0
            s[a]["errors"] += bool(r["error"])
        v, j = n.get("vote"), n.get("judge")
        human = None
        if v:
            voted += 1
            human = "tie" if v["winner"] == "tie" else n["order"][int(v["winner"]) - 1]
            if human == "tie":
                ties += 1
            else:
                s[human]["human_wins"] += 1
            for side, label in zip(("1", "2"), n["order"]):
                keep = (v.get("keep") or {}).get(side) or []
                s[label]["shown"] += len(n["runs"][label]["cards"])
                s[label]["kept"] += sum(1 for k in keep[:len(n["runs"][label]["cards"])] if k)
        if j and j["winner"] in ARMS:
            s[j["winner"]]["judge_wins"] += 1
        elif j and j["winner"] == "tie":
            judge_ties += 1
        if human and j and j["winner"] != "error":
            judged_and_voted += 1
            agree += human == j["winner"]
    for a in ARMS:
        x = s[a]
        x["keep_rate"] = x["kept"] / x["shown"] if x["shown"] else None
        x["cards_per_note"] = x["cards"] / x["notes"] if x["notes"] else None
        x["seconds_per_note"] = x["seconds"] / x["notes"] if x["notes"] else None
    return {"arms": s, "voted": voted, "human_ties": ties, "judge_ties": judge_ties,
            "judge_agreement": agree / judged_and_voted if judged_and_voted else None,
            "judge_agreement_n": judged_and_voted}


def vote(cid: str, index: int, v: Vote) -> dict:
    def apply(c: dict) -> None:
        if c.get("revealed_at"):
            raise PermissionError("voting closed — this comparison has been revealed")
        if not 0 <= index < len(c["notes"]):
            raise IndexError(index)
        c["notes"][index]["vote"] = {**v.model_dump(), "comment": v.comment.strip(), "voted_at": _now()}
    return update(cid, apply)


def reveal(cid: str) -> dict:
    comp = update(cid, lambda c: c.update(revealed_at=c.get("revealed_at") or _now()))
    if not comp.get("mlflow_runs"):
        try:
            runs = _log(comp)
            comp = update(cid, lambda c: c.update(mlflow_runs=runs))
        except Exception as e:  # noqa: BLE001 — the reveal itself must not fail on MLflow
            logger.warning("could not log comparison %s to MLflow: %s", cid, e)
    return comp


def _log(comp: dict) -> dict:
    from .mlflow_rest import log_run
    s = summary(comp)
    runs = {}
    for label, arm in comp["arms"].items():
        m = dict(s["arms"][label])
        m.update(judge_agreement=s["judge_agreement"], voted=s["voted"], human_ties=s["human_ties"])
        cards = [{"note": n["path"], "cards": n["runs"].get(label, {}).get("cards", []),
                  "vote": n.get("vote"), "side": str(n["order"].index(label) + 1)} for n in comp["notes"]]
        runs[label] = log_run(
            EVAL_EXPERIMENT, f"{comp['id']}-{label}",
            params={"prompt": arm["prompt"], "prompt_version": arm["prompt_version"], "model": arm["model"],
                    "critic": settings.critic_model, "judge": settings.judge_model,
                    "max_cards": comp["max_cards"], "notes": ", ".join(n["path"] for n in comp["notes"])},
            metrics=m,
            tags={"eval": "blind-compare", "comparison": comp["id"], "variant": label, "name": comp["name"]},
            text_artifacts={"cards.json": cards},
        )
    return runs
