#!/usr/bin/env bash
# Never emit private command output, file names or commit IDs on this runner.
set -euo pipefail
phase="${1:?}"
farm_scripts="$(cd "$(dirname "$0")" && pwd)"
source_dir="$RUNNER_TEMP/goodfood/source"
exec 3>&1
exec >"$RUNNER_TEMP/check-main.log" 2>&1
report_failure() {
  local target
  if [[ "$phase" == unit ]]; then
    # Only report an ordinal from the test driver. Never forward a log line.
    target="$(sed -nE 's/^T1 target ([1-9][0-9]{0,2}) failed$/\1/p' "$RUNNER_TEMP/check-main.log" | head -n 1 || true)"
    if [[ "$target" =~ ^[1-9][0-9]{0,2}$ ]]; then
      printf 'Unit target %d failed.\n' "$target" >&3
    else
      python -IB "$farm_scripts/unit-location.py" "$source_dir" "$RUNNER_TEMP/check-main.log" >&3 2>/dev/null || true
    fi
  elif [[ "$phase" == regression ]]; then
    # Only a bounded suite or stage number may leave the private fixture.
    target="$(sed -nE 's/^suite ([1-9]|[12][0-9]|30) failed$/\1/p' "$RUNNER_TEMP/check-main.log" | head -n 1 || true)"
    if [[ "$target" =~ ^([1-9]|[12][0-9]|30)$ ]]; then
      printf 'Regression suite %d failed.\n' "$target" >&3
    fi
    target="$(sed -nE 's/^Isolated regression stage ([1-6]) failed$/\1/p' "$RUNNER_TEMP/check-main.log" | head -n 1 || true)"
    if [[ "$target" =~ ^[1-6]$ ]]; then
      printf 'Isolated regression stage %d failed.\n' "$target" >&3
    fi
  fi
  echo "::error::Main checks failed in $phase." >&3
}
trap report_failure ERR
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
