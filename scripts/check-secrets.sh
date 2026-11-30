#!/usr/bin/env bash
# Secret scan over the full history of HEAD (BE-22, PLT-40; ADR 0038).
#
# Runs gitleaks from an image pinned by digest, without network, over every
# commit reachable from HEAD. Known development and test values are listed one
# by one in .gitleaksignore. The scan fails when the clone is shallow or when
# gitleaks read fewer commits than expected, so a broken mount or a partial
# checkout cannot pass as "no leaks found".
#
# gitleaks counts a commit only when its patch adds at least one text line:
# merge commits (no patch in `git log -p`), empty commits and commits that only
# rename, delete, change modes or touch binary files are not counted. The
# expected number is computed the same way from `git log --numstat`, run
# inside the scanner image. A line that appears only in a merge resolution is
# not scanned (gitleaks limitation).
#
# Usage: scripts/check-secrets.sh
set -euo pipefail

readonly IMAGE="${GITLEAKS_IMAGE:-ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f}"

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

if [[ "$(git rev-parse --is-shallow-repository)" != "false" ]]; then
  echo "check-secrets: shallow clone; fetch the full history (fetch-depth: 0)" >&2
  exit 1
fi
# The common git directory also serves a linked worktree, whose .git is a file.
git_dir="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
head="$(git rev-parse HEAD)"
# Non-merge commits with at least one added text line (rename detection on,
# as in the scanner's own `git log -p`). The count runs with the git of the
# scanner image on the same read-only mount, so it sees the repository exactly
# as the scanner does: without the working tree's .gitattributes (a `-diff`
# lockfile counts as text) and with the same binary detection.
in_image=(docker run --rm --network none
  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0='*'
  -v "$git_dir:/repo:ro" -v "$repo_root/.gitleaksignore:/config/.gitleaksignore:ro")
numstat="$("${in_image[@]}" --entrypoint git "$IMAGE" -C /repo \
  log --no-merges -M --format='commit %H' --numstat "$head")"
expected="$(awk '
  /^commit / { if (added) n++; added = 0; next }
  $1 ~ /^[0-9]+$/ && $1 > 0 { added = 1 }
  END { if (added) n++; print n + 0 }' <<<"$numstat")"

status=0
log="$("${in_image[@]}" "$IMAGE" git --no-banner --no-color --redact --exit-code 1 \
  --gitleaks-ignore-path /config/.gitleaksignore --log-opts="$head" /repo 2>&1)" || status=$?
printf '%s\n' "$log"

scanned="$(sed -nE 's/.* ([0-9]+) commits scanned.*/\1/p' <<<"$log" | tail -n 1)"
if [[ "$scanned" != "$expected" ]]; then
  echo "check-secrets: scanned ${scanned:-0} of $expected commits" >&2
  exit 1
fi
if [[ $status -ne 0 ]]; then
  echo "check-secrets: leaks found (exit $status)" >&2
  exit 1
fi
echo "check-secrets: $scanned commits with added lines ($(git rev-list --count HEAD) in total), no leaks."
