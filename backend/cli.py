"""EchoVault headless CLI — scan vault for changed notes and generate cards.

Usage:
    python -m backend.cli run [--vault PATH] [--folders k1,k2] [--exclude-path P] [--limit N] [--dry-run] [--backend URL]
    python -m backend.cli staged list
    python -m backend.cli staged reject [--all | card_id ...]

Acceptance of staged cards is intentionally only available through the plugin UI,
which owns flashcards.json.

Environment variables (can also be set in backend/.env):
    ECHOVAULT_VAULT_PATH   — path to the vault root (required for 'run')
    ECHOVAULT_BACKEND_URL  — backend URL (default: http://localhost:8000)
"""
import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

DEFAULT_BACKEND = os.getenv("ECHOVAULT_BACKEND_URL", "http://localhost:8000")
BATCH_SIZE = 10
MIN_IDLE_MINUTES = 30  # skip notes modified less than this long ago (mid-edit)


def _vault_path(arg: str | None) -> Path:
    p = arg or os.getenv("ECHOVAULT_VAULT_PATH", "")
    if not p:
        sys.exit("Error: --vault or ECHOVAULT_VAULT_PATH is required")
    path = Path(p).expanduser().resolve()
    if not path.is_dir():
        sys.exit(f"Error: vault path does not exist: {path}")
    return path


def run_command(args: argparse.Namespace) -> None:
    vault = _vault_path(args.vault)
    scope = [f.strip() for f in args.folders.split(",") if f.strip()] or ["knowledge"]
    backend = args.backend
    session_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    # Import after .env is loaded so ECHOVAULT_STORE_PATH is set before config is read
    from backend.app.tools import vault_scan
    from backend.app.tools.card_store import compute_diff, record_processed
    from backend.app.staged_queue import append_staged

    pending = vault_scan.idle_pending(
        vault, scope, exclude_paths=args.exclude_path, min_idle_minutes=MIN_IDLE_MINUTES,
    )
    print(f"Scanned {vault} — {len(pending)} pending notes (new or changed vs manifest)")
    if len(pending) > args.limit:
        print(f"Capping this run at {args.limit}; the rest stay pending for the next run")
        pending = pending[:args.limit]

    file_entries = []
    for note in pending:
        content = (vault / note.path).read_text(encoding="utf-8", errors="replace")
        diff = compute_diff(note.path, content)
        if not diff.strip():
            continue
        file_entries.append({"path": note.path, "diff_content": diff, "full_content": content, "max_cards": 10})

    print(f"{len(file_entries)} notes have new content to process")

    if args.dry_run:
        for e in file_entries:
            print(f"  [dry-run] would generate for: {e['path']}")
        return

    if not file_entries:
        print("Nothing to send.")
        return

    total_cards = 0
    batches = [file_entries[i:i + BATCH_SIZE] for i in range(0, len(file_entries), BATCH_SIZE)]
    path_to_full: dict[str, str] = {e["path"]: e["full_content"] for e in file_entries}

    with httpx.Client(timeout=300.0) as client:
        for batch in batches:
            try:
                resp = client.post(
                    f"{backend}/generate-flashcards-batch",
                    json={"files": batch, "max_cards": 10, "source": "background"},
                )
                resp.raise_for_status()
                data = resp.json()

                # Write staged_queue.json and manifest directly on the host
                batch_cards = []
                for fr in data.get("file_results", []):
                    n = len(fr.get("cards", []))
                    total_cards += n
                    status = "ok" if not fr.get("error") else "FAIL"
                    print(f"  {status} {fr['source_note']} ({n} cards)")
                    if not fr.get("error"):
                        for c in fr.get("cards", []):
                            batch_cards.append({**c, "source_note": fr["source_note"]})
                        # Record full content as manifest baseline for incremental diffs
                        full = path_to_full.get(fr["source_note"])
                        if full is not None:
                            record_processed(fr["source_note"], full)

                if batch_cards:
                    append_staged(batch_cards, generated_by="background", session_id=session_id)

            except Exception as e:
                print(f"  Batch error: {e}", file=sys.stderr)

    print(f"\nDone — {total_cards} cards staged from {len(file_entries)} notes")


def staged_list(_args: argparse.Namespace) -> None:
    from backend.app.staged_queue import list_pending
    pending = list_pending()
    print(f"{len(pending)} cards pending review:")
    for c in pending:
        print(f"  [{c['id'][:8]}] {c.get('source_note','?')} — {c.get('question','')[:60]}")


def staged_reject(args: argparse.Namespace) -> None:
    from backend.app.staged_queue import list_pending, reject_cards
    if args.all:
        ids = [c["id"] for c in list_pending()]
    else:
        ids = args.card_ids
    if not ids:
        print("Nothing to reject.")
        return
    removed = reject_cards(ids)
    print(f"Rejected {removed} cards")


def main() -> None:
    parser = argparse.ArgumentParser(description="EchoVault headless CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    run_p = sub.add_parser("run", help="Scan vault and generate cards for changed notes")
    run_p.add_argument("--vault", default=None, help="Vault root path (or set ECHOVAULT_VAULT_PATH)")
    run_p.add_argument("--folders", default="knowledge", help="Comma-separated vault folders to scan (default: knowledge)")
    run_p.add_argument("--exclude-path", action="append", default=[], help="vault-relative folder to skip (repeatable)")
    run_p.add_argument("--limit", type=int, default=10, help="max notes per run (default 10)")
    run_p.add_argument("--dry-run", action="store_true", help="Show what would be sent without calling backend")
    run_p.add_argument("--backend", default=DEFAULT_BACKEND)

    # staged
    staged_p = sub.add_parser("staged", help="Inspect and reject staged cards (acceptance is plugin-only)")
    staged_sub = staged_p.add_subparsers(dest="staged_command", required=True)

    staged_sub.add_parser("list", help="Show pending staged cards")

    reject_p = staged_sub.add_parser("reject", help="Discard staged cards without accepting them")
    reject_p.add_argument("card_ids", nargs="*")
    reject_p.add_argument("--all", action="store_true", help="Reject all pending cards")

    args = parser.parse_args()

    if args.command == "run":
        run_command(args)
    elif args.command == "staged":
        if args.staged_command == "list":
            staged_list(args)
        elif args.staged_command == "reject":
            staged_reject(args)


if __name__ == "__main__":
    main()
