"""Triage-agreement eval: would the critic have rejected the cards Reo rejected?

Reo's Triage decisions are the labels. `build` turns them into a dataset; `run` sends each labelled card
through the critic (grouped by note, as in production) and measures how far its verdicts match, logged
to MLflow (`echovault-cards-evals`). Runs on the server: it makes LLM calls and reads the vault and the
review logs there. The dataset stays in the server's data dir (the repo is public; cards and notes are
personal).

    python -m app.triage_eval build
    python -m app.triage_eval run [--model deepseek/...] [--limit-notes 5]

Label mapping:
- human "reject"                 -> bad
- human "accept" after an edit   -> flawed (the card as generated needed fixing)
- human "accept" without edits   -> good
- rejected via "Reject note"     -> left out: a call about the note, not the card
Critic verdicts map the same way: reject -> bad, improve -> flawed, approve -> good.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .config import settings
from .experiments import EVAL_EXPERIMENT
from .paths import data_dir

logger = logging.getLogger(__name__)

NOTE_LEVEL_COMMENT = "Rejected the whole note"
CARD_FIELDS = ("type", "question", "answer", "options", "correct_answer", "explanation", "option_rationales")


def dataset_path() -> Path:
    return data_dir() / "evals" / "triage_labels.jsonl"


# ── Build ─────────────────────────────────────────────────────────────────────

def _jsonl(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def build_rows(store: Path, vault: Path) -> list[dict]:
    """One row per decided staged card (from staged_archive*.jsonl + the review logs)."""
    archive: dict[str, dict] = {}
    for f in sorted(store.glob("staged_archive*.jsonl")):  # sync-conflict copies can hold extra decisions
        for r in _jsonl(f):
            if r.get("card_id"):
                archive.setdefault(r["card_id"], r)
    events: dict[str, dict] = {}
    for f in sorted((store / "reviews").glob("*.jsonl")):
        for e in _jsonl(f):
            events.setdefault(e.get("id", ""), e)
    edits: dict[str, dict] = {}
    for e in sorted(events.values(), key=lambda e: e.get("ts", "")):
        if e.get("type") == "edit" and e.get("card_id"):
            edits.setdefault(e["card_id"], {}).update(e.get("fields") or {})

    rows, note_sha = [], {}
    for cid, r in archive.items():
        item, decision = r.get("item") or {}, events.get(r.get("decision_event_id"), {})
        note = item.get("source_note", "")
        if note not in note_sha:
            p = vault / note
            note_sha[note] = hashlib.sha256(p.read_bytes()).hexdigest()[:12] if p.is_file() else None
        comment = decision.get("comment", "")
        rows.append({
            "card_id": cid,
            "note": note,
            "note_sha_at_build": note_sha[note],
            "card": {k: item.get(k) for k in CARD_FIELDS},
            "decision": r.get("decision"),
            "edited": cid in edits,
            "edit_fields": edits.get(cid),
            "reasons": decision.get("reasons", []),
            "comment": comment,
            "note_level": comment == NOTE_LEVEL_COMMENT,
            "decided_at": r.get("decided_at"),
            "generated_at": item.get("generated_at"),
            "variant": item.get("variant"),
        })
    rows.sort(key=lambda x: (x["note"], x["card_id"]))
    return rows


def human_label(row: dict) -> str | None:
    if row["note_level"]:
        return None
    if row["decision"] == "reject":
        return "bad"
    return "flawed" if row["edited"] else "good"


def build(out: Path | None = None) -> dict:
    out = out or dataset_path()
    rows = build_rows(Path(settings.echovault_store_path), Path(settings.echovault_vault_path))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    labels = Counter(human_label(r) or "note-level" for r in rows)
    return {"path": str(out), "rows": len(rows), "notes": len({r["note"] for r in rows}), "labels": dict(labels)}


# ── Score ─────────────────────────────────────────────────────────────────────

VERDICT_LABEL = {"reject": "bad", "improve": "flawed", "approve": "good"}


def score(pairs: list[tuple[str, str, list[str]]]) -> dict:
    """pairs = (human label, critic label, human reasons). Binary scores treat "bad" as the positive class."""
    n = len(pairs)
    if not n:
        return {"n": 0}
    hb = [h == "bad" for h, _, _ in pairs]
    cb = [c == "bad" for _, c, _ in pairs]
    tp = sum(h and c for h, c in zip(hb, cb))
    tn = sum(not h and not c for h, c in zip(hb, cb))
    fp = sum(c and not h for h, c in zip(hb, cb))
    fn = sum(h and not c for h, c in zip(hb, cb))
    agree = (tp + tn) / n
    pe = ((tp + fp) / n) * ((tp + fn) / n) + ((tn + fn) / n) * ((tn + fp) / n)
    kappa = (agree - pe) / (1 - pe) if pe < 1 else 0.0
    # "Not good" = bad or flawed: did the critic flag (reject or improve) what Reo rejected or had to fix?
    hn = [h != "good" for h, _, _ in pairs]
    cn = [c != "good" for _, c, _ in pairs]
    flag_tp = sum(h and c for h, c in zip(hn, cn))
    by_reason: dict[str, list[bool]] = {}
    for h, c, reasons in pairs:
        if h == "bad":
            for r in reasons or ["(no reason)"]:
                by_reason.setdefault(r, []).append(c == "bad")
    labels = ("good", "flawed", "bad")
    return {
        "n": n,
        "agreement": agree,
        "kappa": kappa,
        "reject_precision": tp / (tp + fp) if tp + fp else None,
        "reject_recall": tp / (tp + fn) if tp + fn else None,
        "flag_recall": flag_tp / sum(hn) if sum(hn) else None,
        "critic_reject_rate": sum(cb) / n,
        "human_reject_rate": sum(hb) / n,
        "always_accept_agreement": 1 - sum(hb) / n,
        "recall_by_reason": {r: sum(v) / len(v) for r, v in by_reason.items()},
        "confusion": {h: {c: sum(1 for a, b, _ in pairs if a == h and b == c) for c in labels} for h in labels},
    }


async def _critic_for_note(note: str, rows: list[dict], agent, sem) -> list[dict]:
    from .agents.critic import review_cards
    from .notes import resolve_note
    from .schemas import FlashcardPair

    async with sem:
        try:
            text = resolve_note(note).read_text(encoding="utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            return [{**r, "critic": None, "error": f"note unreadable: {e}"} for r in rows]
        cards, ok = [], []
        for r in rows:
            try:
                cards.append(FlashcardPair(**{k: v for k, v in r["card"].items() if v is not None}))
                ok.append(r)
            except Exception as e:  # noqa: BLE001 — a card the schema now refuses counts as bad
                logger.info("card %s no longer validates: %s", r["card_id"], e)
                r["critic"], r["critic_reason"] = "reject", f"schema: {e}"[:200]
        try:
            verdicts, _ = await review_cards(cards, text, note, agent=agent) if cards else ({}, None)
        except Exception as e:  # noqa: BLE001
            return [{**r, "critic": r.get("critic"), "error": str(e)[:200]} for r in rows]
        for i, r in enumerate(ok):
            v = verdicts.get(i)
            r["critic"] = v.verdict if v else "approve"
            r["critic_reason"] = v.reason if v else "(no verdict returned)"
        return rows


async def run(model: str | None = None, limit_notes: int | None = None, log: bool = True) -> dict:
    from .agents.critic import CRITIC_SYSTEM, CriticResponse
    from .utils.llm_retry import make_openrouter_model

    path = dataset_path()
    raw = path.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    rows = [r for r in rows if human_label(r)]
    by_note: dict[str, list[dict]] = {}
    for r in rows:
        by_note.setdefault(r["note"], []).append(r)
    notes = sorted(by_note)[:limit_notes] if limit_notes else sorted(by_note)

    agent = None
    if model and model != settings.critic_model:
        from pydantic_ai import Agent
        agent = Agent(make_openrouter_model(model, settings.openrouter_api_key),
                      system_prompt=CRITIC_SYSTEM, output_type=CriticResponse)
    sem = asyncio.Semaphore(settings.job_concurrency)
    done = await asyncio.gather(*(_critic_for_note(n, by_note[n], agent, sem) for n in notes))
    scored = [r for group in done for r in group]
    pairs = [(human_label(r), VERDICT_LABEL[r["critic"]], r["reasons"]) for r in scored if r.get("critic")]
    result = score(pairs)
    result["errors"] = sum(1 for r in scored if not r.get("critic"))

    disagreements = [
        {"note": r["note"], "question": r["card"]["question"], "human": human_label(r), "reasons": r["reasons"],
         "comment": r["comment"], "critic": r["critic"], "critic_reason": r.get("critic_reason")}
        for r in scored if r.get("critic") and VERDICT_LABEL[r["critic"]] != human_label(r)
    ]
    # Kept on disk first, so a logging failure never loses a paid-for run
    runs = data_dir() / "evals" / "triage_runs"
    runs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (runs / f"{stamp}.json").write_text(json.dumps({"model": model or settings.critic_model, **result,
                                                     "disagreements": disagreements}, indent=1, default=str))
    if log:
        from . import mlflow_rest
        from .agents.critic import RUBRIC
        rubric_version = next((line.split("**Version:**")[1].strip().split()[0]
                               for line in RUBRIC.splitlines() if "**Version:**" in line), "?")
        metrics = {k: v for k, v in result.items() if isinstance(v, (int, float)) and v is not None}
        metrics.update({"recall_" + (re.sub(r"[^a-z0-9]+", "_", k.lower()).strip("_") or "none"): v
                        for k, v in result["recall_by_reason"].items()})
        result["mlflow"] = mlflow_rest.log_run(
            EVAL_EXPERIMENT, f"triage-agreement {model or settings.critic_model}",
            params={"eval": "triage-agreement", "critic_model": model or settings.critic_model,
                    "rubric_version": rubric_version, "dataset_sha": hashlib.sha256(raw.encode()).hexdigest()[:12],
                    "dataset_rows": len(rows), "notes": len(notes),
                    "critic_source_chars": settings.critic_source_chars},
            metrics=metrics,
            tags={"eval": "triage-agreement", "ran_at": datetime.now(timezone.utc).isoformat()},
            text_artifacts={"scores.json": {k: v for k, v in result.items() if k != "mlflow"},
                            "disagreements.json": disagreements},
        )
    result["disagreements"] = disagreements
    return result


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m app.triage_eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="write the labelled dataset from Triage decisions")
    r = sub.add_parser("run", help="score the critic against the labels and log to MLflow")
    r.add_argument("--model", help="critic model to try (default: the live critic)")
    r.add_argument("--limit-notes", type=int)
    r.add_argument("--no-log", action="store_true")
    args = ap.parse_args()
    if args.cmd == "build":
        print(json.dumps(build(), indent=2))
    else:
        out = asyncio.run(run(args.model, args.limit_notes, log=not args.no_log))
        dis = out.pop("disagreements")
        print(json.dumps(out, indent=2, default=str))
        print(f"\n{len(dis)} disagreements (full list in the MLflow run's disagreements.json)")


if __name__ == "__main__":
    main()
