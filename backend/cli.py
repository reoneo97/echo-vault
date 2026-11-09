"""EchoVault headless CLI — scan vault for changed notes and generate cards.

Usage:
    python -m backend.cli run [--vault PATH] [--since MINUTES] [--folders k1,k2] [--dry-run] [--backend URL]
    python -m backend.cli staged list [--backend URL]
    python -m backend.cli staged accept [--all | card_id ...] [--backend URL]
    python -m backend.cli staged reject [--all | card_id ...] [--backend URL]

Environment variables (can also be set in backend/.env):
    ECHOVAULT_VAULT_PATH   — path to the vault root (required for 'run')
    ECHOVAULT_BACKEND_URL  — backend URL (default: http://localhost:8000)
"""
import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

DEFAULT_BACKEND = os.getenv("ECHOVAULT_BACKEND_URL", "http://localhost:8000")
BATCH_SIZE = 10
MIN_IDLE_MINUTES = 30  # skip notes modified less than this long ago


def _vault_path(arg: str | None) -> Path:
    p = arg or os.getenv("ECHOVAULT_VAULT_PATH", "")
    if not p:
        sys.exit("Error: --vault or ECHOVAULT_VAULT_PATH is required")
    path = Path(p).expanduser().resolve()
    if not path.is_dir():
        sys.exit(f"Error: vault path does not exist: {path}")
    return path


def scan_notes(
    vault: Path,
    since_minutes: int,
    folders: list[str],
) -> list[Path]:
    """Return vault-relative .md paths that changed within [30min, since_minutes] ago."""
    now = time.time()
    min_age = MIN_IDLE_MINUTES * 60
    max_age = since_minutes * 60
    results = []

    for md in vault.rglob("*.md"):
        rel = md.relative_to(vault)
        parts = rel.parts
        # Skip files whose basename starts with _
        if parts[-1].startswith("_"):
            continue
        # Apply folder prefix filter
        if folders and not any(str(rel).startswith(f + "/") or str(rel).startswith(f) for f in folders):
            continue
        try:
            mtime = md.stat().st_mtime
        except OSError:
            continue
        age = now - mtime
        if age < min_age:
            continue  # still being written
        if age > max_age:
            continue  # older than the window
        results.append(md)

    return results


def run_command(args: argparse.Namespace) -> None:
    vault = _vault_path(args.vault)
    folders = [f.strip() for f in args.folders.split(",") if f.strip()] if args.folders else []
    backend = args.backend

    # Import here so ECHOVAULT_STORE_PATH is loaded from .env before config is imported
    from backend.app.tools.card_store import compute_diff

    notes = scan_notes(vault, since_minutes=args.since, folders=folders)
    print(f"Scanned {vault} — {len(notes)} notes in window")

    if not notes:
        print("Nothing to generate.")
        return

    # Build file entries, skipping notes with no diff
    file_entries = []
    for md in notes:
        rel = str(md.relative_to(vault))
        content = md.read_text(encoding="utf-8", errors="replace")
        diff = compute_diff(rel, content)
        if not diff.strip():
            continue
        file_entries.append({"path": rel, "diff_content": diff, "max_cards": 10})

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
    with httpx.Client(timeout=300.0) as client:
        for batch in batches:
            try:
                resp = client.post(
                    f"{backend}/generate-flashcards-batch",
                    json={"files": batch, "max_cards": 10, "source": "background"},
                )
                resp.raise_for_status()
                data = resp.json()
                for fr in data.get("file_results", []):
                    n = len(fr.get("cards", []))
                    total_cards += n
                    status = "✓" if not fr.get("error") else "✗"
                    print(f"  {status} {fr['source_note']} ({n} cards)")
            except Exception as e:
                print(f"  Batch error: {e}", file=sys.stderr)

    print(f"\nDone — {total_cards} cards staged from {len(file_entries)} notes")


def staged_list(args: argparse.Namespace) -> None:
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(f"{args.backend}/staged")
        resp.raise_for_status()
        data = resp.json()
    pending = data.get("pending", [])
    print(f"{data['count']} cards pending review:")
    for c in pending:
        print(f"  [{c['id'][:8]}] {c.get('source_note','?')} — {c.get('question','')[:60]}")


def staged_accept(args: argparse.Namespace) -> None:
    if args.all:
        # Fetch all IDs first
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{args.backend}/staged")
            resp.raise_for_status()
            ids = [c["id"] for c in resp.json().get("pending", [])]
    else:
        ids = args.card_ids
    if not ids:
        print("Nothing to accept.")
        return
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(f"{args.backend}/staged/accept", json={"card_ids": ids})
        resp.raise_for_status()
    print(f"Accepted {resp.json()['accepted']} cards into live store")


def staged_reject(args: argparse.Namespace) -> None:
    if args.all:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{args.backend}/staged")
            resp.raise_for_status()
            ids = [c["id"] for c in resp.json().get("pending", [])]
    else:
        ids = args.card_ids
    if not ids:
        print("Nothing to reject.")
        return
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(f"{args.backend}/staged/reject", json={"card_ids": ids})
        resp.raise_for_status()
    print(f"Rejected {resp.json()['rejected']} cards")


def main() -> None:
    parser = argparse.ArgumentParser(description="EchoVault headless CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    run_p = sub.add_parser("run", help="Scan vault and generate cards for changed notes")
    run_p.add_argument("--vault", default=None, help="Vault root path (or set ECHOVAULT_VAULT_PATH)")
    run_p.add_argument("--since", type=int, default=1440, help="Process notes changed in last N minutes (default 1440=24h)")
    run_p.add_argument("--folders", default="", help="Comma-separated folder prefixes to include (e.g. knowledge)")
    run_p.add_argument("--dry-run", action="store_true", help="Show what would be sent without calling backend")
    run_p.add_argument("--backend", default=DEFAULT_BACKEND)

    # staged
    staged_p = sub.add_parser("staged", help="Manage the staged card queue")
    staged_sub = staged_p.add_subparsers(dest="staged_command", required=True)

    list_p = staged_sub.add_parser("list", help="Show pending staged cards")
    list_p.add_argument("--backend", default=DEFAULT_BACKEND)

    accept_p = staged_sub.add_parser("accept", help="Accept staged cards into live store")
    accept_p.add_argument("card_ids", nargs="*")
    accept_p.add_argument("--all", action="store_true", help="Accept all pending cards")
    accept_p.add_argument("--backend", default=DEFAULT_BACKEND)

    reject_p = staged_sub.add_parser("reject", help="Reject and discard staged cards")
    reject_p.add_argument("card_ids", nargs="*")
    reject_p.add_argument("--all", action="store_true", help="Reject all pending cards")
    reject_p.add_argument("--backend", default=DEFAULT_BACKEND)

    args = parser.parse_args()

    if args.command == "run":
        run_command(args)
    elif args.command == "staged":
        if args.staged_command == "list":
            staged_list(args)
        elif args.staged_command == "accept":
            staged_accept(args)
        elif args.staged_command == "reject":
            staged_reject(args)


if __name__ == "__main__":
    main()
