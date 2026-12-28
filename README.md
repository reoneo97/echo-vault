<p align="center">
  <img src="assets/icon.svg" alt="EchoVault" width="96" height="96" />
</p>

<h1 align="center">EchoVault</h1>

<p align="center">
  AI-powered flashcard generation for Obsidian using git diffs and spaced repetition.
</p>

<p align="center">
  Write notes, commit changes, and EchoVault automatically generates flashcards from what's new — then schedules reviews with FSRS, which predicts when you are about to forget each card.
</p>

---

## How It Works

1. Write or edit notes in Obsidian
2. Run **Commit & Generate Flashcards** — the plugin commits your vault and extracts per-file diffs
3. Each file's new content is sent to a Python backend which calls an LLM in parallel (via OpenRouter) to create flashcards
4. Cards are stored locally in your vault as JSON, each attributed to its source note
5. Run **Review Flashcards** to study due cards with spaced repetition scheduling

## Card Types

- **Q&A** — classic question and answer
- **Multiple Choice** — pick from 4 options with instant correct/incorrect feedback
- **True / False** — binary choice with color-coded feedback

## Architecture

```
Obsidian Plugin (TypeScript + React)     Python Backend (FastAPI + Docker)
┌──────────────────────────────┐         ┌──────────────────────────────┐
│  Git ops (commit, diff)      │         │  OpenRouter LLM API          │
│  Flashcard storage           │── diff ─▶  Logfire tracing             │
│  FSRS scheduling             │◀─ cards ─│                              │
│  React sidebar UI            │         └──────────────────────────────┘
└──────────────────────────────┘
```

(Prometheus + Grafana were removed for now — a single-user tool run manually
doesn't get much from live dashboards; MLflow covers the eval/backtest side.)

- **Plugin** handles everything local: UI, git, storage, review scheduling
- **Backend** handles LLM calls, metrics, and tracing — runs in Docker
- Reviews work fully offline — the backend is only needed for generating new cards

---

## Quick Start

### 1. Configure the backend

```bash
cp backend/.env.example backend/.env
```

Edit `backend/.env` and add your keys:

```
OPENROUTER_API_KEY=sk-or-...
OPENROUTER_MODEL=qwen/qwen3.5-9b
LOGFIRE_TOKEN=pylf_...        # optional — omit to disable tracing
```

### 2. The server

The backend (card generation, tutor) and the review app + web UI run on the homelab
server, not on this Mac. Notes reach it read-only via Syncthing; traces go to the homelab
MLflow at https://mlflow.reoneo.dev.

```bash
make deploy    # build the web UI, ship review_app/ + backend/, restart both services
make status    # health of https://echovault.reoneo.dev/backend and /api
make logs      # tail both services on the server
```

The server's secrets live in `/srv/echovault/backend.env` (root-only), never in the repo.

### 3. Install the plugin

Build and copy to your vault:

```bash
make install PLUGIN_DEST="/path/to/your/vault/.obsidian/plugins/echo-vault"
```

Enable the plugin in Obsidian → Settings → Community Plugins.

---

## Daily Workflow

- **Web app:** https://echovault.reoneo.dev — dashboard, review, triage, tutor, card browser, generate.
- **Obsidian:** "Commit & generate" starts a job on the server for the changed notes; new cards
  appear in triage (here or on the web) once they sync back.
- **CLI:** `python -m backend.cli run` (all notes with new content) or `generate NOTE…`.

---

## Development

```bash
# Plugin — watch mode with auto-install to test vault
make start

# Tests
make test          # plugin + backend
make test-plugin   # vitest
make test-backend  # pytest
```

For backend changes, rebuild and restart the container:
```bash
make restart
```

---

## Usage

| Command | What it does |
|---|---|
| **Commit & Generate Flashcards** | Commits vault changes, extracts the diff, generates flashcards via LLM |
| **Regenerate from Active Note** | Force-generates cards from the currently open note |
| **Import Existing Notes** | Gradually import notes from an existing vault (10 at a time) |
| **Review Flashcards** | Opens the sidebar with due cards — answer then rate (Again / Hard / Good / Easy) |
| **Browse All Cards** | Search, filter, and manage all flashcards |

Keyboard shortcuts during review: `Space` to reveal answer, `1–4` to rate (Again / Hard / Good / Easy).

---

## Configuration

### Backend `.env`

| Variable | Default | Description |
|---|---|---|
| `OPENROUTER_API_KEY` | — | Required. Get one at openrouter.ai |
| `OPENROUTER_MODEL` | `qwen/qwen3.5-9b` | LLM model for card generation |
| `LOGFIRE_TOKEN` | — | Optional. Enables distributed tracing via Logfire |
| `ENVIRONMENT` | `development` | Passed to Logfire as the service environment |

### Plugin settings

| Setting | Default | Description |
|---|---|---|
| Backend URL | `https://echovault.reoneo.dev/backend` | The server backend (all LLM work runs there) |
| Flashcard folder | `EchoVault` | Vault folder for storing card data |
| Max cards per generation | `10` | Global cap on cards per commit |
| Scoped folders | *(empty)* | Only process notes inside these folders (comma-separated, e.g. `knowledge`). Empty = entire vault. **Set this if your vault has a structured layout.** |
| Exclude file prefixes | `_` | Skip files whose basename starts with these prefixes (comma-separated). The default `_` skips auto-generated index files such as `_index.md`. Clear to process all files. |

---

## Agent / MCP path

Beyond the plugin, EchoVault exposes a headless CLI and an MCP server for LLM
agents. Cards generated this way land in a **staged queue** for human approval
before entering your live deck.

```bash
# Scan vault for changed notes and stage cards (run manually or via launchd)
python -m backend.cli run          # server scans its synced notes; --dry-run to preview

# MCP server for Claude Desktop / second-brain agents
python -m echo_mcp.echo
```

See **[docs/mcp-integration.md](docs/mcp-integration.md)** for full setup,
Claude Desktop config, launchd scheduling, and the tool reference.

---

## Project Structure

```
echo-vault/
├── Makefile               # make deploy / status / logs / install / test
├── docs/                  # design docs — mcp-integration.md, ml-roadmap.md, tutor-design.md …
├── evals/                 # evaluation harness -- structural, LLM-judge, dedup, backtest
├── mcp/                   # MCP server (echo.py) — exposes tools to LLM agents
├── launchd/               # Mac launchd plist for scheduled CLI runs
├── plugin/                # Obsidian plugin (TypeScript + React)
├── backend/
│   ├── Dockerfile
│   ├── app/               # FastAPI application
│   ├── cli.py             # headless runner + staged queue CLI
│   └── monitoring/        # Prometheus + Grafana config (unused for now, kept for later)
└── vault/                 # Test vault for development
```
