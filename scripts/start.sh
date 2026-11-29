#!/usr/bin/env bash
# Démarre l'API en production (npm run start, et pm2 par ecosystem.config.cjs) : adresse et port lus dans config.json.
# pm2 lance ce fichier plutôt que npm : il affiche ainsi la version du package.json de Shard-API (pm2 la cherche en
# remontant depuis le fichier lancé).
set -e
cd "$(dirname "$0")/.."
. .venv/bin/activate
HOST=$(python -c "import json; print(json.load(open('config.json'))['api']['production']['ip'])")
PORT=$(python -c "import json; print(json.load(open('config.json'))['api']['production']['port'])")
exec python -m uvicorn api.main:app --host "$HOST" --port "$PORT"
