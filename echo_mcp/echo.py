"""EchoVault MCP server — exposes card generation and review tools to LLM agents.

Start:
    cd /path/to/echo-vault
    python -m echo_mcp.echo            # stdio transport (default for Claude Desktop)
    python -m echo_mcp.echo --http     # SSE transport at http://localhost:8001

The server delegates all writes to the backend HTTP API so the asyncio write
lock and atomic file operations in staged_queue.py are always respected.

Configure the backend URL via ECHOVAULT_BACKEND_URL (default: http://localhost:8000).
"""
import os
import sys
from pathlib import Path

import httpx
from fastmcp import FastMCP

# Load .env from the backend directory so ECHOVAULT_BACKEND_URL is available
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
        "for human review before they enter the live deck."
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
    with _client() as c:
        resp = c.post("/generate-flashcards-batch", json={
            "files": [{"path": path, "diff_content": content, "max_cards": max_cards}],
            "max_cards": max_cards,
            "source": "mcp",
        })
        resp.raise_for_status()
    data = resp.json()
    file_results = data.get("file_results", [])
    total = sum(len(fr.get("cards", [])) for fr in file_results)
    errors = [fr["error"] for fr in file_results if fr.get("error")]
    return {
        "staged": total,
        "source_note": path,
        "errors": errors,
    }


@mcp.tool()
def pending_cards() -> dict:
    """List all cards currently in the staged review queue."""
    with _client() as c:
        resp = c.get("/staged")
        resp.raise_for_status()
    return resp.json()


@mcp.tool()
def accept_cards(card_ids: list[str]) -> dict:
    """Accept staged cards into the live flashcard store.

    Args:
        card_ids: List of card IDs to accept (from pending_cards()).
    """
    with _client() as c:
        resp = c.post("/staged/accept", json={"card_ids": card_ids})
        resp.raise_for_status()
    return resp.json()


@mcp.tool()
def reject_cards(card_ids: list[str]) -> dict:
    """Remove cards from the staged queue without adding them to the live store.

    Args:
        card_ids: List of card IDs to reject (from pending_cards()).
    """
    with _client() as c:
        resp = c.post("/staged/reject", json={"card_ids": card_ids})
        resp.raise_for_status()
    return resp.json()


@mcp.tool()
def reviews_due(limit: int = 20) -> dict:
    """List flashcards that are due for review today or earlier.

    Args:
        limit: Maximum number of cards to return (default 20, max 200).
    """
    with _client() as c:
        resp = c.get("/reviews/due", params={"limit": limit})
        resp.raise_for_status()
    return resp.json()


@mcp.tool()
def grade_review(card_id: str, quality: int) -> dict:
    """Apply an SM-2 grade to a reviewed card, updating its next review date.

    Args:
        card_id: The ID of the card that was reviewed.
        quality: SM-2 quality score 0-5 (0=Again, 2=Hard, 3=Good, 4=Easy, 5=Perfect).
    """
    with _client() as c:
        resp = c.post("/reviews/grade", json={"card_id": card_id, "quality": quality})
        resp.raise_for_status()
    return resp.json()


if __name__ == "__main__":
    if "--http" in sys.argv:
        mcp.run(transport="sse", host="0.0.0.0", port=8001)
    else:
        mcp.run()
