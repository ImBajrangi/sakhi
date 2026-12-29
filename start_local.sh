#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
fi
exec "$DIR/.venv/bin/uvicorn" app.server:app --host 127.0.0.1 --port 8787
