#!/usr/bin/env bash
# Offline tests with a synthetic Git repo and a stub for the read-only API call.
set -euo pipefail
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export RUNNER_TEMP="$tmp" GITHUB_OUTPUT="$tmp/output"
repo="$tmp/goodfood/source"
git init -q "$repo"
commit() {
  git -C "$repo" -c user.name=Test -c user.email=test@example.invalid commit -q --allow-empty -m test
}
commit
export FAKE_SHA
FAKE_SHA="$(git -C "$repo" rev-parse HEAD)"
gh() {
  [[ "$*" == 'api repos/Mom-s-Food/goodfood-main/git/ref/heads/main --jq .object.sha' ]] || return 1
  printf '%s\n' "$FAKE_SHA"
}
export -f gh
check() {
  local result=pass
  bash scripts/source-digest.sh "$2" > "$tmp/log" 2>&1 || result=fail
  [[ "$result" == "$1" ]] || { echo "Unexpected result for $2"; exit 1; }
  if grep -Fq "$FAKE_SHA" "$tmp/log"; then echo "Revision in log"; exit 1; fi
}
check pass select
export EXPECTED_DIGEST REQUIRE_DIGEST=true
EXPECTED_DIGEST="$(sed -n 's/^digest=//p' "$GITHUB_OUTPUT")"
[[ "$EXPECTED_DIGEST" =~ ^[0-9a-f]{64}$ ]]
check pass verify
commit
check fail verify
EXPECTED_DIGEST=invalid check fail verify
EXPECTED_DIGEST='' check fail verify
REQUIRE_DIGEST='' EXPECTED_DIGEST='' check pass verify
REQUIRE_DIGEST='' check fail verify
FAKE_SHA='invalid' check fail select
echo "Source selection and revision checks passed."
