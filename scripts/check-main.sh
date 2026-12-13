#!/usr/bin/env bash
# Never emit private command output, file names or commit IDs on this runner.
set -euo pipefail
phase="${1:?}"
source_dir="$RUNNER_TEMP/goodfood/source"
exec 3>&1
exec >"$RUNNER_TEMP/check-main.log" 2>&1
trap 'echo "::error::Main checks failed in $phase." >&3' ERR
if [[ "$phase" == checkout ]]; then
  mkdir -p "$RUNNER_TEMP/goodfood"
  GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
    clone --single-branch --branch main https://github.com/Mom-s-Food/goodfood-main.git "$source_dir"
  unset GH_TOKEN
  REQUIRE_DIGEST=true bash scripts/source-digest.sh verify
else
  cd "$source_dir"
  # Report only a line number in the checked-in driver, never its command or log.
  bash -c 'trap '\''echo "Driver line $LINENO failed." >&3'\'' ERR; source "$0" "$@"' scripts/ci/farm-main.sh "$phase"
fi
echo "Passed $phase." >&3
