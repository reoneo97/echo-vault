"""EchoVault maintenance CLI.

  python -m app.cli seed   [--dry-run] ...   baseline existing notes in the manifest
  python -m app.cli status                    notes a headless run would process

The vault root is the parent of ECHOVAULT_STORE_PATH.
"""
import argparse
import subprocess
import sys
from pathlib import Path

from .tools import card_store, vault_scan


def _git_changed_since(root: Path, ref: str, scope: list[str]) -> list[str]:
    out = subprocess.check_output(
        ["git", "diff", "--name-only", "--diff-filter=AMR", ref, "HEAD", "--", *scope],
        cwd=root, text=True,
    )
    return [line for line in out.splitlines() if line.endswith(".md")]


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--scope", action="append", default=None, help="vault folder to include (default: knowledge)")
    p.add_argument("--exclude-path", action="append", default=[], help="vault-relative folder to skip, e.g. knowledge/career")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="echovault")
    sub = ap.add_subparsers(dest="cmd", required=True)

    seed = sub.add_parser("seed", help="baseline existing notes without generating cards")
    _common(seed)
    seed.add_argument("--leave-unseeded", action="append", default=[], metavar="PATH",
                      help="note to leave out of the baseline so it counts as new (repeatable)")
    seed.add_argument("--leave-unseeded-since", metavar="GIT_REF",
                      help="leave out every note added/modified/renamed since this git ref")
    seed.add_argument("--dry-run", action="store_true")

    status = sub.add_parser("status", help="list notes that are new or changed vs the manifest")
    _common(status)

    args = ap.parse_args(argv)
    scope = args.scope or ["knowledge"]
    root = card_store._store_path().parent

    if args.cmd == "seed":
        leave = list(args.leave_unseeded)
        if args.leave_unseeded_since:
            leave += _git_changed_since(root, args.leave_unseeded_since, scope)
        report = vault_scan.seed_manifest(root, scope, exclude_paths=args.exclude_path,
                                          leave_unseeded=leave, dry_run=args.dry_run)
        verb = "would seed" if args.dry_run else "seeded"
        print(f"{verb} {report.seeded} notes; {report.already_tracked} already tracked; "
              f"{len(report.left_unseeded)} left unseeded (new)")
        for p in report.left_unseeded:
            print(f"  new: {p}")
        return 0

    pending = vault_scan.pending_notes(root, scope, exclude_paths=args.exclude_path)
    print(f"{len(pending)} pending notes")
    for p in pending:
        print(f"  {p.status:8} {p.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
