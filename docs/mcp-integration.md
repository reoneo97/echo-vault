# EchoVault MCP Integration

Agent-centric card generation: a headless CLI runner, an MCP server for LLM
agents, and a staged review queue that keeps background-generated cards out of
your live deck until you approve them.

---

## Architecture

```
                 ┌────────────────────────────────────┐
                 │          EchoVault Backend          │
 Plugin ─────────▶  POST /generate-flashcards-batch   │
                 │                                     │
 CLI runner ─────▶  source="background"  ──▶ staged   │
                 │                          queue      │
 MCP agent ──────▶  source="mcp"         ──▶  │       │
                 │                             │       │
                 │  POST /staged/accept  ◀─────┘       │
                 │       │                             │
                 │       ▼                             │
                 │  flashcards.json (live store)       │
                 └────────────────────────────────────┘
```

**Key invariant:** all writes to `flashcards.json` and `staged_queue.json` go
through the backend HTTP API. The asyncio write lock in `staged_queue.py` is
only effective inside one process — routing all callers through `localhost:8000`
keeps that guarantee.

---

## Staged Queue

Cards generated with `source="background"` or `source="mcp"` land in
`EchoVault/staged_queue.json` instead of the live store. They stay there until
you accept or reject them — through the plugin's staging panel, the CLI, or an
MCP tool.

Endpoints:

| Endpoint | Description |
|---|---|
| `GET /staged` | List pending cards |
| `POST /staged/accept` | Move cards to live store (`{"card_ids": [...]}`) |
| `POST /staged/reject` | Discard cards (`{"card_ids": [...]}`) |

---

## Headless CLI Runner

Scans the vault for notes that have changed since the last run (manifest-based,
no git dependency), generates cards, and stages them.

### Setup

Add to `backend/.env`:

```
ECHOVAULT_VAULT_PATH=/path/to/your/vault
ECHOVAULT_BACKEND_URL=https://echovault.reoneo.dev/backend   # default: the homelab server
```

### Commands

```bash
# Scan and generate (defaults: knowledge/ folder, 24h lookback)
python -m backend.cli run

# With options
python -m backend.cli run \
  --vault ~/second-brain/notes \
  --folders knowledge \
  --limit 20 \
  --dry-run          # preview without sending to backend

# Staged queue management
python -m backend.cli staged list
python -m backend.cli staged accept --all
python -m backend.cli staged accept card-abc123 card-def456
python -m backend.cli staged reject card-xyz789
```

### Options (`run`)

| Flag | Default | Description |
|---|---|---|
| `--vault` | `$ECHOVAULT_VAULT_PATH` | Vault root directory |
| `--folders` | `knowledge` | Comma-separated folder scope |
| `--exclude-path` | — | Additional path prefixes to skip |
| `--limit` | `50` | Max notes per run (queues the rest for next run) |
| `--dry-run` | off | Print what would be sent, make no HTTP calls |
| `--backend` | `$ECHOVAULT_BACKEND_URL` | Backend URL |

### Skip rules (applied before diffing)

1. Files not under `--folders` prefix
2. Files whose basename starts with `_` (auto-generated indexes)
3. Files modified **less than 30 minutes ago** (probably mid-edit)

---

## MCP Server

Exposes EchoVault as a set of tools for LLM agents (Claude Desktop, second-brain
agent, etc.). All writes go through the backend.

### Start

```bash
# stdio transport — for Claude Desktop / Claude Code MCP config
python -m echo_mcp.echo

# SSE transport — for HTTP-based agents
python -m echo_mcp.echo --http   # listens on http://localhost:8001
```

### Claude Desktop config

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "echovault": {
      "command": "python",
      "args": ["-m", "echo_mcp.echo"],
      "cwd": "/path/to/echo-vault"
    }
  }
}
```

### Tools

| Tool | Description |
|---|---|
| `generate_cards(path, content, max_cards?)` | Generate cards from a note; stages results for review |
| `pending_cards()` | List cards in the staged queue |
| `accept_cards(card_ids)` | Accept staged cards into the live deck |
| `reject_cards(card_ids)` | Discard staged cards |
| `reviews_due(limit?)` | List cards due for review today |
| `grade_review(card_id, quality)` | Grade a review (0–5); appends to `reviews/mcp.jsonl`, replayed into the SM-2 schedule by plugin and phone app |

### Example agent session

```
> Generate cards from my RoPE embeddings note
  → generate_cards("knowledge/ml/rope.md", <content>)
  ← {"staged": 7, "source_note": "knowledge/ml/rope.md"}

> Show me the pending cards
  → pending_cards()
  ← {"pending": [...7 cards...], "count": 7}

> Accept all of them
  → accept_cards(["id1", "id2", ...])
  ← {"accepted": 7}
```

---

## Scheduled Runs (Mac launchd)

Install the provided plist to run the CLI every 4 hours:

```bash
# Copy the plist
cp launchd/com.reoneo.echovault.plist ~/Library/LaunchAgents/

# Edit the plist — replace the placeholder vault path and working directory
nano ~/Library/LaunchAgents/com.reoneo.echovault.plist

# Load it
launchctl load ~/Library/LaunchAgents/com.reoneo.echovault.plist

# Check it's registered
launchctl list | grep echovault

# Run immediately (for testing)
launchctl start com.reoneo.echovault

# Logs
tail -f ~/Library/Logs/echovault.log
```

The plist runs `python -m backend.cli run --folders knowledge` from the
repo root every 14400 seconds (4 hours). Edit `StartInterval` to change
the cadence.

**Note:** the backend must be running when the job fires. Use `make up` to
start it, or add a `docker compose up -d` step to the plist's
`ProgramArguments`.

---

## Manifest-Based Change Detection

The CLI uses `EchoVault/manifest.json` (not git) to track what has been
processed. This is cron-safe — the cron job never commits to your vault.

```json
{
  "knowledge/ml/rope.md": {
    "content": "...",
    "processed_at": "2026-11-09T10:00:00Z"
  }
}
```

- **First run:** a note with no manifest entry returns its full content as the diff
- **Subsequent runs:** only lines added since last processing are sent
- `record_processed()` is called automatically after cards are staged (source=background/mcp)

To baseline the manifest without generating cards (useful on first setup):

```bash
python -m backend.app.cli seed --vault ~/second-brain/notes --folders knowledge --dry-run
python -m backend.app.cli seed --vault ~/second-brain/notes --folders knowledge
```

---

## New Backend Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/staged` | List staged cards |
| `POST` | `/staged/accept` | Accept card IDs into live store |
| `POST` | `/staged/reject` | Discard card IDs |
| `GET` | `/reviews/due` | Cards due for review (`?limit=20`) |
| `POST` | `/reviews/grade` | Grade a card `{"card_id", "quality": 0-5}` |
