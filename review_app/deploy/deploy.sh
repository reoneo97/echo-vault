#!/usr/bin/env bash
# Deploy the review app (API + web UI) and the backend (generation jobs, tutor) to the homelab LXC.
# Run from the repo root on the Mac:
#   review_app/deploy/deploy.sh root@<lxc-tailscale-ip>
# First run also installs uv and the systemd units. Re-run to ship updates.
# One-time manual step: /srv/echovault/backend.env (OPENROUTER_API_KEY etc., mode 600) — never in the repo.
set -euo pipefail

HOST="${1:?usage: deploy.sh root@<lxc-host>}"
APP=/srv/echovault/app

# Build the web UI (web/) into review_app/review_app/static — the one backend serves API + UI
(cd web && npm ci --silent && npm run build --silent)

rsync -az --delete \
  --exclude .venv --exclude __pycache__ --exclude tests --exclude '*.egg-info' \
  review_app/ "$HOST:$APP/"

# Backend: code only (no .env, logs, local MLflow db, tests, venv)
rsync -az --delete \
  --exclude .venv --exclude __pycache__ --exclude tests --exclude '*.egg-info' --exclude logs \
  --exclude .env --exclude '*.db' --exclude .pytest_cache --exclude .ruff_cache --exclude .DS_Store --exclude Dockerfile --exclude .dockerignore \
  backend/ "$HOST:/srv/echovault/backend/"

ssh "$HOST" bash -s <<EOF
set -euo pipefail
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
mkdir -p /srv/echovault/EchoVault/reviews
chown -R syncthing:syncthing /srv/echovault/EchoVault/reviews
cd $APP && UV_PROJECT_ENVIRONMENT=$APP/.venv uv sync --no-dev --frozen
chown -R syncthing:syncthing $APP
install -m 644 $APP/deploy/echovault-review.service /etc/systemd/system/echovault-review.service
systemctl daemon-reload
systemctl enable --now echovault-review
systemctl restart echovault-review
sleep 2
curl -sf http://127.0.0.1:8000/api/health && echo " <- review app healthy"

# Backend shares the review app's package (event parsing, deck building): ../review_app
ln -sfn $APP /srv/echovault/review_app
mkdir -p /srv/echovault/backend-data
chown syncthing:syncthing /srv/echovault/backend-data
cd /srv/echovault/backend && UV_PROJECT_ENVIRONMENT=/srv/echovault/backend/.venv uv sync --no-dev --frozen
chown -R syncthing:syncthing /srv/echovault/backend
test -f /srv/echovault/backend.env || { echo "missing /srv/echovault/backend.env (OPENROUTER_API_KEY)"; exit 1; }
install -m 644 /srv/echovault/backend/deploy/echovault-backend.service /etc/systemd/system/echovault-backend.service
systemctl daemon-reload
systemctl enable --now echovault-backend
systemctl restart echovault-backend
for i in \$(seq 1 20); do curl -sf http://127.0.0.1:8100/health >/dev/null && break; sleep 1; done
curl -sf http://127.0.0.1:8100/health && echo " <- backend healthy"
EOF
