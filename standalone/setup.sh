#!/bin/sh
# Prepares ./data for the Kilojoin Relay containers (they run as user 1000, with no root).
set -eu
cd "$(dirname "$0")"
command -v docker >/dev/null || { echo "Docker is not installed: https://docs.docker.com/engine/install/"; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 is needed (docker compose …)"; exit 1; }
mkdir -p data/strfry-db data/run data/settings data/tor/relay
chmod 700 data/run data/tor data/tor/relay
[ -f .env ] || cp .env.example .env
if [ "$(stat -c %u data)" != 1000 ]; then
  echo "The containers run as user 1000: giving ./data to it (needs sudo)."
  sudo chown -R 1000:1000 data
fi
echo "Ready. Start it with:  docker compose up -d"
echo "Then open http://127.0.0.1:7177 on this machine for the relay's .onion address and settings."
