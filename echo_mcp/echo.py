"""EchoVault MCP server — exposes card generation and review tools to LLM agents.

Start:
    cd /path/to/echo-vault
    python -m echo_mcp.echo            # stdio transport (default for Claude Desktop)
    python -m echo_mcp.echo --http     # SSE transport at http://localhost:8001

The backend handles LLM calls only; this server owns vault state (staged_queue.json,
manifest.json) and writes them directly to the host filesystem.

Configure via backend/.env:
    ECHOVAULT_BACKEND_URL   — default http://localhost:8000
    ECHOVAULT_STORE_PATH    — path to <vault>/EchoVault/
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastmcp import FastMCP

_env = Path(__file__).parent.parent / "backend" / ".env"
if _env.exists():
    from dotenv import load_dotenv
    load_dotenv(_env)

BACKEND = os.getenv("ECHOVAULT_BACKEND_URL", "http://localhost:8000")

mcp = FastMCP(
    name="EchoVault",
    instructions=(
        "EchoVault generates flashcards from your notes and schedules spaced-repetition "
        "reviews using SM-2. Cards generated via this MCP server land in a staged queue "
        "for human review before they enter the live deck. "
        "Accept staged cards through the Obsidian plugin dashboard."
    ),
)


def _client() -> httpx.Client:
    return httpx.Client(base_url=BACKEND, timeout=300.0)


@mcp.tool()
def generate_cards(
    path: str,
    content: str,
    max_cards: int = 10,
) -> dict:
    """Generate flashcards for a note and add them to the staged review queue.

    Args:
        path: Vault-relative path of the note (e.g. "knowledge/ml/rope.md").
        content: Full markdown text of the note to generate cards from.
        max_cards: Maximum number of cards to generate (1-20, default 10).
    """
    from backend.app.staged_queue import append_staged
    from backend.app.tools.card_store import record_processed

    session_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    with _client() as c:
        resp = c.post("/generate-flashcards-batch", json={
            "files": [{"path": path, "diff_content": content, "full_content": content, "max_cards": max_cards}],
            "max_cards": max_cards,
            "source": "mcp",
        })
        resp.raise_for_status()

    data = resp.json()
    file_results = data.get("file_results", [])
    total = 0
    errors = []
    for fr in file_results:
        if fr.get("error"):
            errors.append(fr["error"])
            continue
        cards = fr.get("cards", [])
        total += len(cards)
        if cards:
            staged = [{**c, "source_note": fr["source_note"]} for c in cards]
            append_staged(staged, generated_by="mcp", session_id=session_id)
        # Record full content as manifest baseline
        record_processed(fr["source_note"], content)

    return {"staged": total, "source_note": path, "errors": errors}


@mcp.tool()
def pending_cards() -> dict:
    """List all cards currently in the staged review queue."""
    from backend.app.staged_queue import list_pending
    pending = list_pending()
    return {"pending": pending, "count": len(pending)}


@mcp.tool()
def reject_cards(card_ids: list[str]) -> dict:
    """Remove cards from the staged queue without adding them to the live store.

    Args:
        card_ids: List of card IDs to reject (from pending_cards()).
    """
    from backend.app.staged_queue import reject_cards as _reject
    removed = _reject(card_ids)
    return {"rejected": removed}


@mcp.tool()
def reviews_due(limit: int = 20) -> dict:
    """List flashcards that are due for review today or earlier.

    Args:
        limit: Maximum number of cards to return (default 20, max 200).
    """
    from datetime import date
    from backend.app.tools.card_store import _load_flashcards, _store_path
    today = date.today().isoformat()
    try:
        data = _load_flashcards(_store_path())
    except RuntimeError:
        return {"cards": [], "count": 0}
    due = [c for c in data.get("cards", []) if c.get("nextReviewDate", "9999-12-31") <= today]
    due.sort(key=lambda c: c.get("nextReviewDate", ""))
    return {"cards": due[:limit], "count": len(due)}


@mcp.tool()
def grade_review(card_id: str, quality: int) -> dict:
    """Apply an SM-2 grade to a reviewed card, updating its next review date.

    Note: avoid using this while the EchoVault plugin is open in Obsidian,
    as both will write flashcards.json. Close Obsidian first or accept the
    last-write-wins behaviour.

    Args:
        card_id: The ID of the card that was reviewed.
        quality: SM-2 quality score 0-5 (0=Again, 2=Hard, 3=Good, 4=Easy, 5=Perfect).
    """
    from datetime import datetime, timezone
    from backend.app.tools.card_store import _load_flashcards, _store_path, _save_flashcards
    from backend.app.sm2 import sm2

    if not 0 <= quality <= 5:
        return {"error": "quality must be 0-5"}
    try:
        store = _store_path()
    except RuntimeError as e:
        return {"error": str(e)}

    data = _load_flashcards(store)
    for i, card in enumerate(data.get("cards", [])):
        if card.get("id") == card_id:
            result = sm2(
                quality=quality,
                repetitions=card.get("repetitions", 0),
                easiness_factor=card.get("easinessFactor", 2.5),
                interval=card.get("interval", 0),
            )
            data["cards"][i] = {
                **card,
                "repetitions": result["repetitions"],
                "easinessFactor": result["easiness_factor"],
                "interval": result["interval"],
                "nextReviewDate": result["next_review_date"],
                "lastReviewedAt": datetime.now(timezone.utc).isoformat(),
            }
            _save_flashcards(store, data)
            return {"card_id": card_id, "updated": result}
    return {"error": f"card {card_id!r} not found"}


if __name__ == "__main__":
    if "--http" in sys.argv:
        mcp.run(transport="sse", host="0.0.0.0", port=8001)
    else:
        mcp.run()
