#!/usr/bin/env bash
# Copy this repo to a server and (re)start it with docker compose.
#   deploy/deploy.sh <user>@<server-ip>
# The first run creates /opt/energyads/.env with a random database password.
set -euo pipefail
TARGET="${1:?usage: deploy/deploy.sh user@host}"
DIR=/opt/energyads
cd "$(dirname "$0")/.."

ssh "$TARGET" "sudo mkdir -p $DIR && sudo chown \$(id -u):\$(id -g) $DIR"
rsync -az --delete \
  --exclude .git --exclude .venv --exclude '*.db' --exclude .env \
  --exclude __pycache__ --exclude .pytest_cache --exclude '*.egg-info' \
  --exclude node_modules --exclude frontend/dist \
  ./ "$TARGET:$DIR/"

ssh "$TARGET" bash -s <<REMOTE
set -euo pipefail
cd $DIR
if ! docker compose version >/dev/null 2>&1; then
  echo "Installing Docker (with the compose plugin)..."
  curl -fsSL https://get.docker.com | sudo sh
fi
if [ ! -f .env ]; then
  printf 'POSTGRES_PASSWORD=%s\nSITE_ADDRESS=:80\n' "\$(openssl rand -hex 24)" > .env
  chmod 600 .env
  echo "Created $DIR/.env"
fi
if ! grep -q '^ADMIN_TOKEN=' .env; then
  printf 'ADMIN_TOKEN=%s\n' "\$(openssl rand -hex 24)" >> .env
  echo "Added ADMIN_TOKEN to $DIR/.env (read it with: grep ADMIN_TOKEN $DIR/.env)"
fi
sudo docker compose up -d --build
sudo docker compose ps
# Daily agents (deploy/daily.sh): news signals and carbon intensity at 06:00.
sudo cp deploy/energyads-daily.service deploy/energyads-daily.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now energyads-daily.timer >/dev/null
systemctl list-timers energyads-daily.timer --no-pager | head -2
REMOTE

echo "Deployed. Open http://${TARGET#*@}/"
