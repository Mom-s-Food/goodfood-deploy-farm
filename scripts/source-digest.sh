#!/usr/bin/env bash
# Public runner logs must never contain a private commit ID or checkout path.
set -euo pipefail

fail() {
  echo "::error::Cannot verify the requested private main revision. Run again from current main." >&2
  exit 1
}

case "${1:-}" in
  select)
    revision="$(gh api repos/Mom-s-Food/goodfood-main/git/ref/heads/main --jq .object.sha 2>/dev/null)" || fail
    ;;
  verify)
    if [[ -z "${EXPECTED_DIGEST:-}" && "${REQUIRE_DIGEST:-}" != true ]]; then
      exit 0
    fi
    [[ "${EXPECTED_DIGEST:-}" =~ ^[0-9a-f]{64}$ ]] || fail
    revision="$(git -C "$RUNNER_TEMP/goodfood/source" rev-parse --verify HEAD 2>/dev/null)" || fail
    ;;
  *) fail ;;
esac
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || fail
digest="$(printf %s "$revision" | sha256sum | cut -d' ' -f1)"
if [[ "$1" == select ]]; then
  printf 'digest=%s\n' "$digest" >> "$GITHUB_OUTPUT"
else
  [[ "$digest" == "$EXPECTED_DIGEST" ]] || fail
fi
