#!/usr/bin/env bash
# Browser journeys of the chat window (ASS-42-A2, ASS-42-A5, ASS-44-A5, ASS-46-A1, ASS-47-A2).
#
# Serves assist-api with the stand-ins of the tests on 127.0.0.1
# (tests/design_serve.py, with Dora for the first use and a trigger file for a
# due reminder) and runs tests/browser/journeys.mjs in Chromium of the design
# check's playwright-core (.pk/, scripts/design-tools.sh).
#
# Usage (from the repository root): scripts/browser-check.sh PORT REPORT
#   PORT     free port on 127.0.0.1 for assist-api
#   REPORT   where the JSON report of the journeys is written
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: scripts/browser-check.sh PORT REPORT" >&2
  exit 2
fi
port=$1
report=$2
if [[ ! -d .pk/node_modules/playwright-core ]]; then
  echo "browser-check: .pk is missing, run scripts/design-tools.sh first" >&2
  exit 2
fi
if ! [[ "${port}" =~ ^[0-9]{4,5}$ ]] || ((port < 1024 || port > 65535)); then
  echo "browser-check: port must be between 1024 and 65535" >&2
  exit 2
fi

work=$(mktemp -d)
state="${work}/storage-state.json"
fresh="${work}/fresh-state.json"
list="${work}/pages.txt"
trigger="${work}/deliver"
server=""
cleanup() {
  if [[ -n "${server}" ]]; then kill "${server}" 2>/dev/null || true; fi
  rm -rf "${work}"
}
trap cleanup EXIT

PYTHONPATH=src:tests uv run --locked python tests/design_serve.py \
  --port "${port}" --storage-state "${state}" --pages "${list}" \
  --fresh-state "${fresh}" --deliver-on "${trigger}" &
server=$!
for _ in $(seq 1 100); do
  [[ -s "${fresh}" ]] && break
  kill -0 "${server}" 2>/dev/null || { echo "browser-check: assist-api did not start" >&2; exit 2; }
  sleep 0.3
done
[[ -s "${fresh}" ]] || { echo "browser-check: no signed-in session" >&2; exit 2; }

node tests/browser/journeys.mjs "http://127.0.0.1:${port}" "${list}" "${state}" "${fresh}" "${trigger}" "${report}"
