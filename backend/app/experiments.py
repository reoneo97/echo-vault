"""Live A/B test of generator variants, measured by triage decisions.

While an experiment runs, every generation job (manual or scheduled) sends each note to arm A or B
at random (stable for that note in that job) and tags the staged cards with
`variant: {experiment, arm, prompt, prompt_version, model, model_used}`. Triage never shows it, so
decisions stay blind. The tag travels into staged_archive.jsonl with the item, which is what the
metrics below read, together with decisions, edits and reviews from the event logs.

Arms are pinned to a prompt *version* when the experiment starts, so moving an alias mid-test
doesn't change what an arm generates.

File: {data_dir}/live_experiment.json = {"current": {...} | null, "past": [...]}
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from .paths import data_dir

logger = logging.getLogger(__name__)

ARMS = ("A", "B")
EVAL_EXPERIMENT = "echovault-cards-evals"  # MLflow experiment for offline and live comparisons
_lock = threading.Lock()
_prompt_cache: dict[str, tuple[str, str]] = {}  # pinned ref -> (text, version); pinned versions never change


class ArmSpec(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=200)  # name@alias | name/<version> | name
    model: str = Field(..., min_length=1, max_length=200)


class LiveRequest(BaseModel):
    name: str = Field("", max_length=120)
    arms: list[ArmSpec] = Field(..., min_length=2, max_length=2)
    target_per_arm: int = Field(150, ge=10, le=5000)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _path() -> Path:
    return data_dir() / "live_experiment.json"


def _read() -> dict:
    try:
        return json.loads(_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {"current": None, "past": []}


def _write(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, p)


# ── Variants ─────────────────────────────────────────────────────────────────

def pin(spec: ArmSpec) -> dict:
    """Resolve an arm's prompt reference to a fixed version now. Returns the stored arm config."""
    from .prompt_registry import fetch_prompt, parse_ref
    name, _, _ = parse_ref(spec.prompt)
    text, version = fetch_prompt(spec.prompt)
    pinned = f"{name}/{version}"
    _prompt_cache[pinned] = (text, version)
    return {"prompt": spec.prompt, "pinned": pinned, "prompt_version": version, "model": spec.model}


def variant(arm: dict):
    """The generator Variant for a stored (pinned) arm config. Blocking (may fetch the prompt)."""
    from .agents.generator import Variant
    from .prompt_registry import fetch_prompt
    ref = arm["pinned"]
    if ref not in _prompt_cache:
        _prompt_cache[ref] = fetch_prompt(ref)
    text, version = _prompt_cache[ref]
    return Variant(prompt_ref=ref, prompt_version=version, prompt_text=text, model=arm["model"])


def assign_arm(experiment_id: str, job_id: str, note_path: str) -> str:
    h = hashlib.sha256(f"{experiment_id}|{job_id}|{note_path}".encode()).digest()
    return ARMS[h[0] % 2]


# ── Live experiment lifecycle ────────────────────────────────────────────────

def current() -> dict | None:
    return _read().get("current")


def start(req: LiveRequest) -> dict:
    arms = {label: pin(spec) for label, spec in zip(ARMS, req.arms)}
    with _lock:
        data = _read()
        if data.get("current"):
            raise ValueError("a live experiment is already running — stop it first")
        exp = {
            "id": "live-" + uuid.uuid4().hex[:8], "name": req.name.strip() or "Live A/B",
            "status": "running", "started_at": _now(), "stopped_at": None,
            "target_per_arm": req.target_per_arm, "arms": arms,
            "notes_run": {a: 0 for a in ARMS}, "empty_notes": {a: 0 for a in ARMS},
        }
        data["current"] = exp
        _write(data)
    logger.info("live experiment %s started: %s", exp["id"], arms)
    return exp


def record_note(experiment_id: str, arm: str, n_cards: int) -> None:
    """Count a note an arm ran on (notes that end with 0 cards never reach the queue otherwise)."""
    with _lock:
        data = _read()
        exp = data.get("current")
        if not exp or exp["id"] != experiment_id:
            return
        exp["notes_run"][arm] = exp["notes_run"].get(arm, 0) + 1
        if n_cards == 0:
            exp["empty_notes"][arm] = exp["empty_notes"].get(arm, 0) + 1
        _write(data)


def stop() -> dict:
    with _lock:
        data = _read()
        exp = data.get("current")
        if not exp:
            raise ValueError("no live experiment is running")
        exp["status"], exp["stopped_at"] = "stopped", _now()
        data["current"] = None
        data["past"] = [exp] + data.get("past", [])[:19]
        _write(data)
    return exp


def find(experiment_id: str) -> dict | None:
    data = _read()
    for exp in [data.get("current")] + data.get("past", []):
        if exp and exp["id"] == experiment_id:
            return exp
    return None


def set_mlflow_runs(experiment_id: str, runs: dict) -> None:
    with _lock:
        data = _read()
        for exp in [data.get("current")] + data.get("past", []):
            if exp and exp["id"] == experiment_id:
                exp["mlflow_runs"] = runs
        _write(data)


# ── Metrics ──────────────────────────────────────────────────────────────────

def _archive(store: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        with (store / "staged_archive.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                out.setdefault(rec.get("card_id"), rec)
    except FileNotFoundError:
        pass
    return out


def two_proportion_p(k1: int, n1: int, k2: int, n2: int) -> float | None:
    """Two-sided p-value for a difference in proportions (normal approximation)."""
    if min(n1, n2) == 0:
        return None
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = abs(k1 / n1 - k2 / n2) / se
    return math.erfc(z / math.sqrt(2))


def metrics(exp: dict, store: Path | None = None) -> dict:
    """Per-arm triage and review outcomes for an experiment's cards."""
    from review_app.cards import card_events
    from review_app.decisions import winning_decisions
    from review_app.replay import surviving_reviews

    from .deck import load_events
    from .staged_queue import load_staged
    from .tools.card_store import _store_path

    store = store or _store_path()
    events = load_events(store)
    winners = winning_decisions(events)
    edited = {e.card_id for e in card_events(events) if e.action == "edit"}
    reviews: dict[str, list] = defaultdict(list)
    for r in surviving_reviews(events):
        reviews[r.card_id].append(r)

    items: dict[str, tuple[dict, dict | None]] = {}
    for cid, rec in _archive(store).items():
        items[cid] = (rec.get("item") or {}, rec)
    for item in load_staged(store).get("pending", []):
        items.setdefault(item.get("id"), (item, None))

    arms: dict[str, dict] = {a: {"cards": 0, "accepted": 0, "rejected": 0, "pending": 0, "edited": 0,
                                 "reasons": Counter(), "reviews": 0, "again": 0, "reviewed_cards": 0,
                                 "notes": set()} for a in ARMS}
    for cid, (item, rec) in items.items():
        v = item.get("variant") or {}
        if v.get("experiment") != exp["id"] or v.get("arm") not in arms:
            continue
        a = arms[v["arm"]]
        a["cards"] += 1
        a["notes"].add((item.get("session_id"), item.get("source_note")))
        d = winners.get(cid)
        decision = rec["decision"] if rec else (d.decision if d else None)
        reasons = (rec or {}).get("reasons") or (list(d.reasons) if d else [])
        if decision == "accept":
            a["accepted"] += 1
            a["edited"] += cid in edited
            rs = reviews.get(cid, [])
            a["reviews"] += len(rs)
            a["again"] += sum(1 for r in rs if r.quality <= 1)
            a["reviewed_cards"] += bool(rs)
        elif decision == "reject":
            a["rejected"] += 1
        else:
            a["pending"] += 1
        a["reasons"].update(reasons)

    out = {}
    for label, a in arms.items():
        decided = a["accepted"] + a["rejected"]
        notes_run = exp.get("notes_run", {}).get(label, 0) or len(a["notes"])
        out[label] = {
            "cards": a["cards"], "decided": decided, "accepted": a["accepted"], "rejected": a["rejected"],
            "pending": a["pending"], "edited": a["edited"],
            "accept_rate": a["accepted"] / decided if decided else None,
            "edit_rate": a["edited"] / a["accepted"] if a["accepted"] else None,
            "notes": notes_run, "empty_notes": exp.get("empty_notes", {}).get(label, 0),
            "cards_per_note": a["cards"] / notes_run if notes_run else None,
            "accepted_per_note": a["accepted"] / notes_run if notes_run else None,
            "reasons": dict(a["reasons"].most_common()),
            "reviews": a["reviews"], "reviewed_cards": a["reviewed_cards"],
            "again_rate": a["again"] / a["reviews"] if a["reviews"] else None,
        }
    A, B = out["A"], out["B"]
    return {"arms": out, "accept_p_value": two_proportion_p(A["accepted"], A["decided"], B["accepted"], B["decided"]),
            "target_per_arm": exp.get("target_per_arm", 150),
            "ready": min(A["decided"], B["decided"]) >= exp.get("target_per_arm", 150)}


def log_to_mlflow(exp: dict) -> dict:
    """One MLflow run per arm with the current metrics. Returns {arm: {experiment_id, run_id}}."""
    from .mlflow_rest import log_run
    m = metrics(exp)
    runs = {}
    for label, arm in exp["arms"].items():
        am = m["arms"][label]
        metric_vals = {k: am[k] for k in ("cards", "decided", "accepted", "rejected", "edited", "accept_rate",
                                          "edit_rate", "notes", "empty_notes", "cards_per_note",
                                          "accepted_per_note", "reviews", "again_rate")}
        metric_vals.update({f"reason_{k}": v for k, v in am["reasons"].items()})
        metric_vals["accept_p_value"] = m["accept_p_value"]
        runs[label] = log_run(
            EVAL_EXPERIMENT, f"{exp['id']}-{label}",
            params={"prompt": arm["prompt"], "prompt_version": arm["prompt_version"], "model": arm["model"],
                    "target_per_arm": exp.get("target_per_arm"), "started_at": exp["started_at"],
                    "stopped_at": exp.get("stopped_at") or ""},
            metrics=metric_vals,
            tags={"eval": "live-ab", "comparison": exp["id"], "variant": label, "name": exp.get("name", "")},
        )
    set_mlflow_runs(exp["id"], runs)
    return runs
