#!/usr/bin/env bash
# Chat demonstration: assist-core with its processing and the Matrix provider,
# against the development stack (make dev-up) and the Matrix server of spike S4.
# Synthetic persons and fixed dev-only values; everything on 127.0.0.1.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"
state="${DEMO_STATE_DIR:-/tmp/papaia-assist-demo}"
mkdir -p "$state"

docker compose -f spikes/s4-channels/docker-compose.yml up -d matrix >/dev/null
for _ in $(seq 1 30); do
  curl -sf http://127.0.0.1:56601/_matrix/client/versions >/dev/null && break
  sleep 1
done

uv run --locked python scripts/demo_chat_setup.py "$state/env"
set -a
# shellcheck disable=SC1091
source "$state/env"
set +a

db="postgresql://assist_owner:dev-only-db@127.0.0.1:56432/assist"
export PYTHONPATH=src
ASSIST_DB_OWNER_DSN="$db" ASSIST_DB_PASSWORD_ASSIST_API=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_CORE=dev-only-db ASSIST_DB_PASSWORD_ASSIST_READER=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_GATE=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_TIMER=dev-only-db \
  uv run --locked python -m app.services.main assist-migrate

export ASSIST_DB_DSN="postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"
export ASSIST_INLET_SOURCE="matrix://dev"
export ASSIST_INLET_SECRET="whsec_ZGV2LW9ubHktbWF0cml4LWJyaWRnZS1zZWNyZXQ="
export ASSIST_CHANNEL_URL="http://127.0.0.1:56511"
export ASSIST_CORE_URL="http://127.0.0.1:56510"
export ASSIST_ASSISTANT_ID="fido" ASSIST_ASSISTANT_NAME="Fido"
export ASSIST_LITELLM_URL="http://127.0.0.1:56400" ASSIST_LITELLM_KEY="sk-dev-only-litellm"
export ASSIST_PLANNER_MODEL="papaia-chat" ASSIST_READER_MODEL="papaia-structured"
# The models of the development stack run on this machine.
export ASSIST_MODEL_MAX_CLASS="professional_secret"
export ASSIST_IMAP_HOST=127.0.0.1 ASSIST_IMAP_PORT=56143
export ASSIST_IMAP_USER=anna@example.test ASSIST_IMAP_PASSWORD=dev-only-mail
export ASSIST_CHANNEL_HOST=127.0.0.1 ASSIST_CHANNEL_PORT=56511

uv run --locked python -c 'import logging, uvicorn; from app.services.main import build
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
uvicorn.run(build("assist-core"), host="127.0.0.1", port=56510, log_level="warning")' &
core=$!
uv run --locked python -m app.services.matrix_bridge &
bridge=$!
trap 'kill "$core" "$bridge" 2>/dev/null || true' EXIT INT TERM

cat <<TXT

Running: assist-core on 127.0.0.1:56510, Matrix provider on 127.0.0.1:56511.
In another terminal:
  uv run --locked python scripts/chat.py anna dm      # Anna writes to Fido directly
  uv run --locked python scripts/chat.py anna group   # group room; start with "Fido,"
  uv run --locked python scripts/chat.py ben group    # Ben in the same group room
Any Matrix client works too: $ASSIST_MATRIX_URL, users anna / ben, password dev-only-user.
Ctrl-C ends.
TXT
wait
