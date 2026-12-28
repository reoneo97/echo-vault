"""EchoVault MCP server — exposes card generation and review tools to LLM agents.

Start:
    cd /path/to/echo-vault
    python -m echo_mcp.echo            # stdio transport (default for Claude Desktop)
    python -m echo_mcp.echo --http     # SSE transport at http://localhost:8001

Generation runs on the homelab server (it reads the notes from its Syncthing copy and owns
staged_queue.json / manifest.json); this MCP server only starts jobs there and never calls an LLM.
Grades and rejections go to this server's own review log (reviews/mcp.jsonl).

Configure via backend/.env:
    ECHOVAULT_BACKEND_URL   — default https://echovault.reoneo.dev/backend
    ECHOVAULT_STORE_PATH    — path to <vault>/EchoVault/
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastmcp import FastMCP

# Review-log replay lives in the dependency-free review_app package; shared, not copied
sys.path.insert(0, str(Path(__file__).parent.parent / "review_app"))

_env = Path(__file__).parent.parent / "backend" / ".env"
if _env.exists():
    from dotenv import load_dotenv
    load_dotenv(_env)

BACKEND = os.getenv("ECHOVAULT_BACKEND_URL", "https://echovault.reoneo.dev/backend")

mcp = FastMCP(
    name="EchoVault",
    instructions=(
        "EchoVault generates flashcards from your notes and schedules spaced-repetition "
        "reviews using FSRS. Cards generated via this MCP server land in a staged queue "
        "for human review before they enter the live deck. "
        "Accept staged cards in the Obsidian plugin or the web app (echovault.reoneo.dev/triage)."
    ),
)


@mcp.tool()
def generate_cards(path: str, max_cards: int = 5, force: bool = False) -> dict:
    """Generate flashcards for a note on the EchoVault server; they land in the staged queue for triage.

    The server reads the note from its own synced copy of the vault and only uses content that is
    new since cards were last made from it (unless force=True). Waits up to ~5 minutes.

    Args:
        path: Vault-relative path of the note (e.g. "knowledge/ml/rope.md").
        max_cards: Maximum number of cards to generate (1-20, default 5).
        force: Use the whole note instead of only what changed since the last run.
    """
    from backend.client import client, start_job, wait_job

    with client(BACKEND) as c:
        try:
            job = start_job(c, paths=[path], max_cards=max_cards, force=force, source="mcp")
        except ValueError as e:
            return {"error": str(e)}
        job = wait_job(c, job["id"], timeout=300)
    note = job["notes"][0] if job["notes"] else {}
    return {"job_id": job["id"], "status": job["status"], "staged": job["total_cards"],
            "source_note": path, "note_status": note.get("status"), "detail": note.get("detail", ""),
            "error": job.get("error", "")}


@mcp.tool()
def pending_cards() -> dict:
    """List all cards currently awaiting triage (staged and not yet accepted/rejected on any device)."""
    from backend.client import read_pending
    pending = read_pending()
    return {"pending": pending, "count": len(pending)}


@mcp.tool()
def reject_cards(card_ids: list[str]) -> dict:
    """Reject staged cards so they never enter the live deck.

    Args:
        card_ids: List of card IDs to reject (from pending_cards()).
    """
    from backend.client import append_events, read_pending
    pending = {c["id"] for c in read_pending()}
    ids = [i for i in card_ids if i in pending]
    if ids:
        append_events(MCP_DEVICE, [{"type": "reject", "card_id": i} for i in ids])
    return {"rejected": len(ids), "unknown": [i for i in card_ids if i not in pending]}


MCP_DEVICE = "mcp"  # this server's own review log: reviews/mcp.jsonl (one writer per file)


def _review_state():
    """Deck (flashcards.json + staged cards accepted on any device) with replayed schedules."""
    import json

    from backend.app.tools.card_store import _load_flashcards, _store_path
    from review_app.decisions import build_deck
    from review_app.events import read_logs
    from review_app.replay import replay

    store = _store_path()
    events = read_logs(store / "reviews") if (store / "reviews").exists() else []
    staged_path = store / "staged_queue.json"
    staged = json.loads(staged_path.read_text()).get("pending", []) if staged_path.exists() else []
    cards, _ = build_deck(_load_flashcards(store).get("cards", []), staged, events)
    created = {c["id"]: (c.get("createdAt") or "1970-01-01")[:10] for c in cards}
    schedules, _ = replay(created, events)
    return store, cards, schedules, events


def _review_day() -> str:
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(hours=4)).date().isoformat()  # same 4am rollover as plugin/phone


@mcp.tool()
def reviews_due(limit: int = 20) -> dict:
    """List flashcards that are due for review today or earlier.

    Args:
        limit: Maximum number of cards to return (default 20, max 200).
    """
    try:
        _, cards, schedules, _ = _review_state()
    except RuntimeError:
        return {"cards": [], "count": 0}
    today = _review_day()
    due = [
        {**c, "nextReviewDate": schedules[c["id"]].due, "repetitions": schedules[c["id"]].repetitions}
        for c in cards if schedules[c["id"]].due <= today
    ]
    due.sort(key=lambda c: c["nextReviewDate"])
    return {"cards": due[:limit], "count": len(due)}


@mcp.tool()
def grade_review(card_id: str, quality: int) -> dict:
    """Record a review grade for a card. Safe to use while Obsidian is open:
    grades go to this server's own review log, which the plugin and phone app replay.

    Args:
        card_id: The ID of the card that was reviewed.
        quality: 0-5 as the plugin uses it (0=Again, 2=Hard, 4=Good, 5=Easy); scheduled with FSRS.
    """
    import json
    import uuid
    from datetime import datetime, timezone

    if not isinstance(quality, int) or not 0 <= quality <= 5:
        return {"error": "quality must be an integer 0-5"}
    try:
        store, cards, _, events = _review_state()
    except RuntimeError as e:
        return {"error": str(e)}
    if not any(c.get("id") == card_id for c in cards):
        return {"error": f"card {card_id!r} not found"}

    seq = max((e.seq for e in events if e.device == MCP_DEVICE), default=0) + 1
    event = {
        "v": 1, "id": str(uuid.uuid4()), "type": "review", "card_id": card_id, "quality": quality,
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "day": _review_day(), "device": MCP_DEVICE, "seq": seq,
    }
    log = store / "reviews" / f"{MCP_DEVICE}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, separators=(",", ":")) + "\n")

    _, _, schedules, _ = _review_state()
    s = schedules[card_id]
    return {"card_id": card_id, "updated": {
        "repetitions": s.repetitions, "stability": s.stability, "difficulty": s.difficulty,
        "interval": s.interval, "next_review_date": s.due,
    }}


if __name__ == "__main__":
    if "--http" in sys.argv:
        mcp.run(transport="sse", host="0.0.0.0", port=8001)
    else:
        mcp.run()
