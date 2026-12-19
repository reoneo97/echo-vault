"""Log a compare_prompts.py result to MLflow: one run per prompt, tagged with a shared comparison id.

    uv run python log_comparison.py result.json --label fact-vs-process
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections import Counter
from pathlib import Path
from statistics import mean

import mlflow

MLFLOW_URL = os.getenv("MLFLOW_URL", "https://mlflow.reoneo.dev")
EXPERIMENT = "echovault-cards-evals"
SCORES = ["question_clarity", "answer_quality", "distractor_quality", "groundedness"]
LEVELS = ["recall", "application", "mechanism", "connection"]
TYPES = ["multiple_choice", "true_false", "standard"]


def summarise(result: dict, variant: str) -> dict[str, float]:
    cards = [c for n in result["notes"] for c in n["variants"][variant]["cards"]]
    judged = [c["judge"] for c in cards if c.get("judge") and "error" not in c["judge"]]
    m: dict[str, float] = {"total_cards": len(cards), "judged_cards": len(judged)}
    for s in SCORES:
        vals = [j[s] for j in judged if isinstance(j.get(s), (int, float))]
        m[f"avg_{s}"] = round(mean(vals), 3) if vals else 0.0
    levels = Counter(j.get("cognitive_level") for j in judged)
    types = Counter(c["type"] for c in cards)
    for lv in LEVELS:
        m[f"cognitive_ratio_{lv}"] = round(levels[lv] / len(judged), 3) if judged else 0.0
    for t in TYPES:
        m[f"ratio_{t}"] = round(types[t] / len(cards), 3) if cards else 0.0
    wins = Counter(n["pairwise"]["winner"] for n in result["notes"])
    other = "baseline" if variant == "candidate" else "candidate"
    m["pairwise_wins"], m["pairwise_losses"], m["pairwise_ties"] = wins[variant], wins[other], wins["tie"]
    m["generation_seconds"] = round(sum(n["variants"][variant]["seconds"] for n in result["notes"]), 1)
    m["failed_notes"] = sum(1 for n in result["notes"] if n["variants"][variant]["error"])
    return m


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("result", type=Path)
    ap.add_argument("--label", default="prompt-ab")
    args = ap.parse_args()
    result = json.loads(args.result.read_text())

    mlflow.set_tracking_uri(MLFLOW_URL)
    mlflow.set_experiment(EXPERIMENT)
    for variant in ("baseline", "candidate"):
        metrics = summarise(result, variant)
        with mlflow.start_run(run_name=f"{args.label}-{variant}"):
            mlflow.set_tags({"comparison": args.label, "variant": variant, "eval": "prompt-ab"})
            mlflow.log_params({"model": result["model"], "critic": result["critic"], "judge": result["judge"],
                               "max_cards": result["max_cards"], "notes": len(result["notes"])})
            mlflow.log_metrics(metrics)
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "prompt.txt").write_text(result["prompts"][variant])
                per_note = [{"note": n["note"], "pairwise": n["pairwise"], **n["variants"][variant]} for n in result["notes"]]
                (Path(d) / "cards.json").write_text(json.dumps(per_note, indent=1))
                mlflow.log_artifacts(d)
        print(variant, json.dumps(metrics))


if __name__ == "__main__":
    main()
