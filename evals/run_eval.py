"""
EchoVault flashcard generation eval.

Sends a set of test notes to the backend, measures structural card quality metrics,
and logs results as an MLflow run so prompt versions can be compared over time.

Usage:
    uv run python run_eval.py
    uv run python run_eval.py --notes fixtures --prompt-version v2
    uv run python run_eval.py --notes /path/to/vault/notes --prompt-version baseline
"""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import httpx
import mlflow
from dotenv import load_dotenv

load_dotenv()

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "standard"
BACKEND_URL = os.getenv("BACKEND_URL", "https://echovault.reoneo.dev/backend")  # homelab server
MLFLOW_URL = os.getenv("MLFLOW_URL", "http://localhost:5001")
EXPERIMENT_NAME = "echovault-cards-evals"


def load_notes(notes_dir: Path) -> list[dict]:
    notes = []
    for path in sorted(notes_dir.glob("*.md")):
        content = path.read_text()
        if content.strip():
            notes.append({"path": path.name, "diff_content": content, "max_cards": 10})
    return notes


def fixture_set_hash(notes_dir: Path) -> str:
    """SHA256 of all fixture file contents sorted by name. Changes if any note is edited."""
    h = hashlib.sha256()
    for path in sorted(notes_dir.glob("*.md")):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:12]


def fixture_set_version(notes_dir: Path) -> str:
    """Read version from manifest.json if present, else return 'unknown'."""
    manifest = notes_dir / "manifest.json"
    if manifest.exists():
        return json.loads(manifest.read_text()).get("version", "unknown")
    return "unknown"


def call_backend(notes: list[dict], backend_url: str) -> tuple[dict, float]:
    """Send notes one at a time so each gets its own timeout.

    The generator→critic pipeline can take 60–120s per note; a single
    mega-request would need a 10min+ HTTP keepalive. Serial requests are
    more resilient: one failure doesn't abort the whole run.
    """
    file_results = []
    t0 = time.perf_counter()
    for note in notes:
        try:
            resp = httpx.post(
                f"{backend_url}/generate-flashcards-batch",
                json={"files": [note], "max_cards": 10, "source": "eval"},
                timeout=900.0,  # backend worst case: generator + critic fallback chains, each attempt capped at 120s
            )
            resp.raise_for_status()
            file_results.extend(resp.json().get("file_results", []))
            print(f"  ✓ {note['path']} ({len(file_results[-1]['cards'])} cards)")
        except Exception as e:
            print(f"  ✗ {note['path']}: {e}")
            file_results.append({"source_note": note["path"], "cards": [], "error": str(e)})
    elapsed = time.perf_counter() - t0
    return {"file_results": file_results}, elapsed


def is_malformed(card: dict) -> str | None:
    """Return a short reason string if the card fails basic structural
    validity, else None. Mechanical only -- no judgement of quality, just
    "is this card even usable". Catches e.g. the correct_answer: null class
    of bug found in production logs."""
    if not card.get("question", "").strip():
        return "empty_question"
    if not card.get("answer", "").strip():
        return "empty_answer"
    if card.get("type") == "multiple_choice":
        options = card.get("options") or []
        correct = card.get("correct_answer")
        if len(options) < 2:
            return "too_few_options"
        if len(set(options)) != len(options):
            return "duplicate_options"
        if not correct:
            return "null_correct_answer"
        if correct not in options:
            return "correct_answer_not_in_options"
    return None


def compute_metrics(response: dict, elapsed: float) -> dict:
    file_results = response.get("file_results", [])
    all_cards = []
    failed_files = 0
    for fr in file_results:
        if fr.get("error"):
            failed_files += 1
        else:
            all_cards.extend(fr.get("cards", []))

    total = len(all_cards)
    if total == 0:
        return {"total_cards": 0, "failed_files": failed_files, "generation_time_seconds": round(elapsed, 2)}

    type_counts = {"standard": 0, "multiple_choice": 0, "true_false": 0}
    question_lengths, answer_lengths = [], []
    malformed_reasons: dict[str, int] = {}

    for card in all_cards:
        type_counts[card.get("type", "standard")] = type_counts.get(card.get("type", "standard"), 0) + 1
        question_lengths.append(len(card.get("question", "").split()))
        answer_lengths.append(len(card.get("answer", "").split()))
        if reason := is_malformed(card):
            malformed_reasons[reason] = malformed_reasons.get(reason, 0) + 1

    malformed_count = sum(malformed_reasons.values())

    metrics = {
        "total_cards": total,
        "cards_per_file": round(total / max(len(file_results), 1), 2),
        "failed_files": failed_files,
        "mcq_ratio": round(type_counts["multiple_choice"] / total, 3),
        "tf_ratio": round(type_counts["true_false"] / total, 3),
        "qa_ratio": round(type_counts["standard"] / total, 3),
        "avg_question_words": round(sum(question_lengths) / total, 1),
        "avg_answer_words": round(sum(answer_lengths) / total, 1),
        "generation_time_seconds": round(elapsed, 2),
        "malformed_card_count": malformed_count,
        "malformed_card_rate": round(malformed_count / total, 3),
    }
    for reason, count in malformed_reasons.items():
        metrics[f"malformed_{reason}"] = count
    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--notes", type=Path, default=FIXTURES_DIR)
    parser.add_argument("--backend", default=BACKEND_URL)
    parser.add_argument("--mlflow", default=MLFLOW_URL)
    parser.add_argument("--prompt-version", default="current")
    args = parser.parse_args()

    notes = load_notes(args.notes)
    if not notes:
        print(f"No .md files found in {args.notes}")
        return

    print(f"Loaded {len(notes)} notes — calling backend at {args.backend} ...")

    # Fetch backend config before running — captures exact model + prompt state
    try:
        config = httpx.get(f"{args.backend}/config", timeout=5.0).json()
        print(f"Backend: {config.get('model')} | temp={config.get('temperature')} | sha={config.get('git_sha')}")
    except Exception:
        print("Warning: could not fetch /config — model params won't be logged")
        config = {}

    response, elapsed = call_backend(notes, args.backend)
    metrics = compute_metrics(response, elapsed)
    metrics["seconds_per_card"] = round(elapsed / max(metrics.get("total_cards", 1), 1), 2)
    total_input_words = sum(len(n["diff_content"].split()) for n in notes)

    print("\nMetrics:")
    for k, v in metrics.items():
        print(f"  {k}: {v}")

    fixture_hash = fixture_set_hash(args.notes)
    fixture_version = fixture_set_version(args.notes)
    print(f"Fixture set: {fixture_version} (hash: {fixture_hash})")

    # Always write the output file — useful even if MLflow is unreachable
    output_path = Path("/tmp/echovault_eval_output.json")
    output_path.write_text(json.dumps(response, indent=2))
    print(f"Output saved to: {output_path}")

    try:
        mlflow.set_tracking_uri(args.mlflow)
        mlflow.set_experiment(EXPERIMENT_NAME)

        with mlflow.start_run() as run:
            mlflow.log_param("prompt_version", args.prompt_version)
            mlflow.log_param("model", config.get("model", "unknown"))
            mlflow.log_param("temperature", config.get("temperature", "unknown"))
            mlflow.log_param("top_p", config.get("top_p", "unknown"))
            mlflow.log_param("max_tokens", config.get("max_tokens", "unknown"))
            mlflow.log_param("max_concurrent_llm", config.get("max_concurrent_llm", "unknown"))
            mlflow.log_param("max_retries", config.get("max_retries", "unknown"))
            mlflow.log_param("generator_reasoning", config.get("generator_reasoning", "unknown"))
            mlflow.log_param("git_sha", config.get("git_sha", "unknown"))
            mlflow.log_param("fixture_set_version", fixture_version)
            mlflow.log_param("fixture_set_hash", fixture_hash)
            mlflow.log_param("num_test_files", len(notes))
            mlflow.log_param("total_input_words", total_input_words)

            for k, v in metrics.items():
                mlflow.log_metric(k, v)

            if prompt_text := config.get("prompt_text"):
                prompt_path = Path("/tmp/echovault_prompt.txt")
                prompt_path.write_text(prompt_text)
                mlflow.log_artifact(str(prompt_path), artifact_path="prompt")

            mlflow.log_artifact(str(output_path), artifact_path="outputs")

            print(f"\nMLflow run: {run.info.run_id}")
            print(f"View at: {args.mlflow}")
    except Exception as e:
        print(f"\nWarning: MLflow logging failed ({e}) — metrics printed above, output at {output_path}")


if __name__ == "__main__":
    main()
