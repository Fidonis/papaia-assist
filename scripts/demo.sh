#!/usr/bin/env bash
# Start assist-api on http://localhost:56500 with page sign-in against the
# development Keycloak (synthetic persons, fixed development values, ADR 0004).
# Needs the development stack: make dev-up.
#
# Usage: scripts/demo.sh        (Ctrl-C stops it)
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

values="docker/dev/dev-values.conf"
value() { grep -E "^$1=" "$values" | cut -d= -f2-; }

kc_port="$(value ASSIST_DEV_KC_PORT || true)"
kc_port="${kc_port:-56080}"
issuer="http://localhost:${kc_port}/realms/papaia"

if ! curl -fsS "${issuer}/.well-known/openid-configuration" > /dev/null; then
  echo "Keycloak is not reachable at ${issuer}; start the stack with: make dev-up" >&2
  exit 1
fi
uv run --locked python docker/dev/keycloak/setup_realm.py

export ASSIST_OIDC_ISSUER="$issuer"
export ASSIST_WEB_CLIENT_ID="assist-web"
# Both clients sign their requests (private_key_jwt); setup_realm.py made the
# development keys under docker/dev/keys/ and registered their public halves.
export ASSIST_WEB_CLIENT_KEY_FILE="$repo_root/docker/dev/keys/assist-web/client.pem"
export ASSIST_PUBLIC_URL="http://localhost:56500"
# Settings, memory and the chat's journal shared with assist-core (ADR 0019).
export ASSIST_DB_DSN="postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"

export PYTHONPATH="$repo_root/src"

# The assistant answers every signed-in person in the chat window (ADR 0020,
# ADR 0060): assist-core with the channel of the web workplace, signed both ways
# with a development secret. anna must exist in the development Keycloak.
export ASSIST_INLET_SECRET="whsec_ZGV2LW9ubHktd2ViLWNoYW5uZWwtc2VjcmV0LTAx"
export ASSIST_CORE_URL="http://127.0.0.1:56510"
anna="$(uv run --locked python -c 'import sys; sys.path.insert(0, "scripts")
from demo_chat_setup import person_of; print(person_of("anna"))')"
if [[ -z "$anna" ]]; then
  echo "Could not find anna in Keycloak" >&2
  exit 1
fi
# The connection registry of the core (papaia ADR 0021), when one runs
# on 56520: anna adds her mailbox on the page "Connections" and Fido reads it
# from there; without it the mailbox comes from the development values below.
if curl -sf http://127.0.0.1:56520/healthz >/dev/null 2>&1; then
  export ASSIST_CONNECT_URL="http://127.0.0.1:56520"
  # The development mail server speaks no TLS.
  export ASSIST_CONNECT_ALLOW_PLAINTEXT=true
  export ASSIST_OIDC_ISSUER="http://localhost:56080/realms/papaia"
  export ASSIST_CORE_CLIENT_SECRET="dev-only-core"
fi
# assist-gate holds the person's grant for the registry (ADR 0027): anna grants
# it on the page "Connections", and Fido then reads her mailbox with her own
# token. The sealing key lives in .secrets/ (ignored by git), created once.
gate_core_secret="whsec_ZGV2LW9ubHktZ2F0ZS1jb3JlLXNlY3JldC0wMDAwMDAwMQ=="
gate_api_secret="whsec_ZGV2LW9ubHktZ2F0ZS1hcGktc2VjcmV0LTAwMDAwMDAwMDE="
grant_keys="$repo_root/.secrets/demo-grant-keys"
if [[ -n "${ASSIST_CONNECT_URL:-}" ]]; then
  if [[ ! -f "$grant_keys/master.key" ]]; then
    mkdir -p "$grant_keys"
    chmod 700 "$grant_keys"
    (umask 077 && head -c 32 /dev/urandom > "$grant_keys/master.key")
  fi
  export ASSIST_GATE_URL="http://127.0.0.1:56530"
  export ASSIST_GATE_CORE_SECRET="$gate_core_secret" ASSIST_GATE_API_SECRET="$gate_api_secret"
  export ASSIST_GATE_CLIENT_ID="assist-gate"
fi
db_owner="postgresql://assist_owner:dev-only-db@127.0.0.1:56432/assist"
ASSIST_DB_OWNER_DSN="$db_owner" ASSIST_DB_PASSWORD_ASSIST_API=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_CORE=dev-only-db ASSIST_DB_PASSWORD_ASSIST_READER=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_GATE=dev-only-db \
  ASSIST_DB_PASSWORD_ASSIST_TIMER=dev-only-db \
  uv run --locked python -m app.services.main assist-migrate >/dev/null
(
  export ASSIST_DB_DSN="postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"
  export ASSIST_INLET_SOURCE="assist-web" ASSIST_CHANNEL="web"
  export ASSIST_CHANNEL_URL="http://127.0.0.1:56500/channel"
  export ASSIST_ASSISTANT_ID="fido" ASSIST_CHANNEL_ACCOUNT="fido"
  export ASSIST_LITELLM_URL="http://127.0.0.1:56400" ASSIST_LITELLM_KEY="sk-dev-only-litellm"
  export ASSIST_PLANNER_MODEL="papaia-chat" ASSIST_READER_MODEL="papaia-structured"
  # The models of the development stack run on this machine.
  export ASSIST_MODEL_MAX_CLASS="professional_secret"
  export ASSIST_IMAP_HOST=127.0.0.1 ASSIST_IMAP_PORT=56143
  export ASSIST_IMAP_USER=anna@example.test ASSIST_IMAP_PASSWORD=dev-only-mail
  if [[ -n "${ASSIST_GATE_URL:-}" ]]; then
    # Only with anna's own token (ADR 0027): without a grant she is asked to
    # confirm by a tap on the page "Connections", and the chat names the code.
    export ASSIST_OWN_TOKEN_ONLY=true
  fi
  exec uv run --locked python -c 'import logging, uvicorn; from app.services.main import build
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
uvicorn.run(build("assist-core"), host="127.0.0.1", port=56510, log_level="warning")'
) &
core=$!
gate=""
if [[ -n "${ASSIST_GATE_URL:-}" ]]; then
  key_provider="file"
  # The gate's master key in OpenBao Transit when the registry's development
  # OpenBao runs on 56782 (dev token only), else the key file.
  if curl -sf http://127.0.0.1:56782/v1/sys/health >/dev/null 2>&1; then
    key_provider=openbao
    (umask 077 && printf 'dev-only-bao' > "$grant_keys/bao-token")
    curl -sf -X POST -H "X-Vault-Token: dev-only-bao" \
      http://127.0.0.1:56782/v1/transit/keys/assist-gate >/dev/null
  fi
  ASSIST_DB_DSN="postgresql://assist_gate:dev-only-db@127.0.0.1:56432/assist" \
    ASSIST_GRANT_KEY_DIR="$grant_keys" ASSIST_GATE_CLIENT_KEY_FILE="$repo_root/docker/dev/keys/assist-gate/client.pem" \
    ASSIST_GRANT_KEY_PROVIDER="$key_provider" ASSIST_OPENBAO_URL="http://127.0.0.1:56782" \
    ASSIST_OPENBAO_TOKEN_FILE="$grant_keys/bao-token" ASSIST_ROOM_CHECKS_PER_MINUTE="${ASSIST_ROOM_CHECKS_PER_MINUTE:-240}" \
    uv run --locked python -c 'import uvicorn; from app.services.main import build
uvicorn.run(build("assist-gate"), host="127.0.0.1", port=56530, log_level="warning")' &
  gate=$!
fi
trap 'kill "$core" ${gate:+"$gate"} 2>/dev/null || true' EXIT INT TERM

cat <<TEXT

  papaia Assist (development) on http://localhost:56500
  Sign in as anna (password: ASSIST_DEV_USER_PASSWORD in ${values}); the chat
  window is the start page. Other pages: /connections, /settings, /transparency,
  /signout.
  The assistant answers every signed-in person; the person comes from the
  signed event of each message.

TEXT
uv run --locked python -c '
import uvicorn
from app.services.main import build
uvicorn.run(build("assist-api"), host="127.0.0.1", port=56500, log_level="info")
'
