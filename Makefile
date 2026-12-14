PLUGIN_SRC = ./plugin
PLUGIN_DEST = /Users/reo/Documents/Reo/data-science/second-brain/notes/.obsidian/plugins/echo-vault
BACKEND_SRC = ./backend

.PHONY: build install configure dev start deploy logs status eval judge dedup backtest test test-plugin test-backend test-review-app

build:
	cd $(PLUGIN_SRC) && npm run build

install: build
	mkdir -p $(PLUGIN_DEST)
	cp $(PLUGIN_SRC)/main.js       $(PLUGIN_DEST)/main.js
	cp $(PLUGIN_SRC)/manifest.json $(PLUGIN_DEST)/manifest.json
	cp $(PLUGIN_SRC)/styles.css    $(PLUGIN_DEST)/styles.css

# Re-apply plugin settings without touching Obsidian UI. Re-run this after
# setting up on a new machine — .obsidian/ is gitignored in the vault.
configure:
	@printf '{\n  "backendUrl": "https://echovault.reoneo.dev/backend",\n  "flashcardFolderPath": "EchoVault",\n  "dataFileName": "flashcards.json",\n  "maxCardsPerGeneration": 10,\n  "hasSeenTutorial": true,\n  "scopedFolders": "knowledge"\n}\n' > $(PLUGIN_DEST)/data.json
	@echo "Configured second-brain vault (scopedFolders=knowledge)"

dev:
	cd $(PLUGIN_SRC) && npm run dev

start: install dev

# ── Server (homelab LXC) ─────────────────────────────────────────────────────
# The backend (generation jobs, tutor) and the review app / web UI run on the server;
# this Mac never calls an LLM. Traces go to the homelab MLflow (https://mlflow.reoneo.dev).
SERVER ?= root@100.73.96.43

deploy:
	review_app/deploy/deploy.sh $(SERVER)

logs:
	ssh $(SERVER) journalctl -u echovault-backend -u echovault-review -f

status:
	@curl -sf https://echovault.reoneo.dev/backend/health && echo "  <- backend"
	@curl -sf https://echovault.reoneo.dev/api/health && echo "  <- review app"

# ── Evals ─────────────────────────────────────────────────────────────────────

eval:
	cd evals && uv run python run_eval.py $(ARGS)

judge:
	cd evals && uv run python judge.py $(ARGS)

dedup:
	cd evals && uv run python dedup_eval.py $(ARGS)

backtest:
	cd evals && uv run python build_historical_fixtures.py $(ARGS)

# ── Tests ─────────────────────────────────────────────────────────────────────

test: test-plugin test-backend test-review-app

test-plugin:
	cd $(PLUGIN_SRC) && npm test

test-backend:
	cd $(BACKEND_SRC) && uv run pytest tests/ -v

test-review-app:
	cd review_app && uv run pytest tests/ -v
