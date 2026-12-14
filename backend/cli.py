"""EchoVault CLI — start card generation on the homelab server and triage from the terminal.

Usage:
    python -m backend.cli run [--limit N] [--max-cards N] [--min-idle M] [--dry-run]
    python -m backend.cli generate NOTE [NOTE ...] [--force] [--max-cards N]
    python -m backend.cli backfill-context [--limit N]
    python -m backend.cli jobs
    python -m backend.cli staged list
    python -m backend.cli staged reject [--all | card_id ...]

Everything that calls an LLM runs on the server (backend at https://echovault.reoneo.dev/backend);
it reads the notes from its Syncthing copy and owns staged_queue.json / manifest.json /
card_context.json. This CLI only starts jobs and shows progress. Rejections are written as events
to reviews/cli.jsonl (this tool's own log); the server drops rejected cards once that syncs.
Acceptance stays in the plugin / web UI.

Environment variables (can also be set in backend/.env):
    ECHOVAULT_BACKEND_URL  — server backend (default: https://echovault.reoneo.dev/backend)
    ECHOVAULT_STORE_PATH   — the vault's EchoVault/ folder (for `staged`)
"""
import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from backend.client import DEFAULT_BACKEND, append_events, client, read_pending, start_job, wait_job  # noqa: E402

CLI_DEVICE = "cli"
MIN_IDLE_MINUTES = 30  # `run` skips notes edited more recently than this (mid-edit)
_ICON = {"done": "ok  ", "skipped": "skip", "failed": "FAIL", "cancelled": "stop", "running": "... ", "waiting": "sync"}


def _printer():
    shown: set[tuple[str, str]] = set()

    def show(job: dict) -> None:
        for n in job["notes"]:
            key = (n["path"], n["status"])
            if key in shown or n["status"] == "queued":
                continue
            shown.add(key)
            extra = f" ({n['cards']} cards)" if n["status"] == "done" else (f" — {n['detail']}" if n["detail"] else "")
            print(f"  {_ICON.get(n['status'], n['status'])} {n['path']}{extra}", flush=True)
    return show


def _follow(c, job: dict) -> int:
    print(f"Job {job['id']} started on the server")
    job = wait_job(c, job["id"], on_update=_printer())
    counts = job.get("counts", {})
    print(f"\n{job['status']}: {job['total_cards']} cards staged from {counts.get('done', 0)} notes"
          + (f", {counts['failed']} failed" if counts.get("failed") else "")
          + (f" — {job['error']}" if job.get("error") else ""))
    return 0 if job["status"] == "done" else 1


def run_command(args: argparse.Namespace) -> int:
    with client(args.backend) as c:
        if args.dry_run:
            notes = c.get("/notes").json()["notes"]
            pending = [n for n in notes if n["status"] != "processed"]
            print(f"{len(pending)} notes on the server have content without cards:")
            for n in pending[:args.limit]:
                print(f"  [dry-run] {n['status']:<7} {n['path']}")
            return 0
        job = start_job(c, all_pending=True, limit=args.limit, max_cards=args.max_cards,
                        min_idle_minutes=args.min_idle, source="cli")
        return _follow(c, job)


def generate_command(args: argparse.Namespace) -> int:
    with client(args.backend) as c:
        job = start_job(c, paths=args.notes, force=args.force, max_cards=args.max_cards, source="cli")
        return _follow(c, job)


def backfill_context(args: argparse.Namespace) -> int:
    with client(args.backend) as c:
        job = start_job(c, kind="backfill-context", limit=args.limit, source="cli")
        return _follow(c, job)


def jobs_command(args: argparse.Namespace) -> int:
    with client(args.backend) as c:
        for j in c.get("/jobs").json()["jobs"]:
            print(f"{j['created_at']}  {j['id']}  {j['kind']:<16} {j['status']:<9} {j['total_cards']:>3} cards  ({j['source']})")
    return 0


def staged_list(_args: argparse.Namespace) -> int:
    pending = read_pending()
    print(f"{len(pending)} cards pending review:")
    for c in pending:
        print(f"  [{c['id'][:8]}] {c.get('source_note','?')} — {c.get('question','')[:60]}")
    return 0


def staged_reject(args: argparse.Namespace) -> int:
    pending = {c["id"]: c for c in read_pending()}
    ids = list(pending) if args.all else [i for i in args.card_ids]
    # allow the 8-char prefixes `staged list` prints
    full = []
    for i in ids:
        match = [p for p in pending if p.startswith(i)]
        if len(match) == 1:
            full.append(match[0])
        else:
            print(f"  skip {i}: {'no' if not match else 'ambiguous'} pending card", file=sys.stderr)
    if not full:
        print("Nothing to reject.")
        return 0
    append_events(CLI_DEVICE, [{"type": "reject", "card_id": i} for i in full])
    print(f"Rejected {len(full)} cards (the server removes them from the queue once this syncs)")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="EchoVault CLI (generation runs on the homelab server)")
    parser.add_argument("--backend", default=DEFAULT_BACKEND, help="server backend URL")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Generate cards for every note with new content (on the server)")
    run_p.add_argument("--limit", type=int, default=10, help="max notes this run (default 10, max 50)")
    run_p.add_argument("--max-cards", type=int, default=5, help="max cards per note (default 5)")
    run_p.add_argument("--min-idle", type=int, default=MIN_IDLE_MINUTES,
                       help=f"skip notes edited in the last N minutes (default {MIN_IDLE_MINUTES})")
    run_p.add_argument("--dry-run", action="store_true", help="List notes that would be processed")

    gen_p = sub.add_parser("generate", help="Generate cards for specific notes (vault-relative paths)")
    gen_p.add_argument("notes", nargs="+")
    gen_p.add_argument("--force", action="store_true", help="use the whole note, not just what changed")
    gen_p.add_argument("--max-cards", type=int, default=None)

    bf_p = sub.add_parser("backfill-context", help="Add explanations/source excerpts to cards lacking them")
    bf_p.add_argument("--limit", type=int, default=50, help="max notes this run (max 50)")

    sub.add_parser("jobs", help="Recent server jobs")

    staged_p = sub.add_parser("staged", help="Inspect and reject staged cards (acceptance: plugin / web)")
    staged_sub = staged_p.add_subparsers(dest="staged_command", required=True)
    staged_sub.add_parser("list", help="Show pending staged cards")
    reject_p = staged_sub.add_parser("reject", help="Reject staged cards")
    reject_p.add_argument("card_ids", nargs="*")
    reject_p.add_argument("--all", action="store_true", help="Reject all pending cards")

    args = parser.parse_args()
    handlers = {"run": run_command, "generate": generate_command, "backfill-context": backfill_context,
                "jobs": jobs_command}
    if args.command == "staged":
        code = staged_list(args) if args.staged_command == "list" else staged_reject(args)
    else:
        code = handlers[args.command](args)
    sys.exit(code)


if __name__ == "__main__":
    main()
