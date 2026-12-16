#!/usr/bin/env bash
set -euo pipefail
python -IB scripts/test-unit-location.py
tmp="$(mktemp -d)"
cleanup() {
  rm -f "$tmp/check-main.log" "$tmp/goodfood/source/scripts/ci/farm-main.sh"
  rmdir "$tmp/goodfood/source/scripts/ci" "$tmp/goodfood/source/scripts" "$tmp/goodfood/source" "$tmp/goodfood" "$tmp"
}
trap cleanup EXIT
mkdir -p "$tmp/goodfood/source/scripts/ci"
cat > "$tmp/goodfood/source/scripts/ci/farm-main.sh" <<'DRIVER'
echo "private-placeholder"
echo "T1 target 123 failed"
echo "T1 target 456 failed private-placeholder"
echo "T1 target 01234 failed"
echo "suite 31 failed"
echo "suite 09 failed"
echo "suite 7 failed private-placeholder"
echo "suite 30 failed"
echo "suite 29 failed"
echo "Isolated regression stage 5 failed"
echo "Isolated regression stage 2 failed private-placeholder"
echo "::warning::private-placeholder"
false
DRIVER
if result="$(RUNNER_TEMP="$tmp" bash scripts/check-main.sh unit 2>&1)"; then exit 1; fi
[[ "$result" == *"Unit target 123 failed."* ]]
[[ "$result" == *"Main checks failed in unit."* ]]
[[ "$result" != *private-placeholder* && "$result" != *456* && "$result" != *01234* ]]
if result="$(RUNNER_TEMP="$tmp" bash scripts/check-main.sh regression 2>&1)"; then exit 1; fi
[[ "$result" != *"Unit target"* && "$result" != *private-placeholder* ]]
[[ "$result" == *"Isolated regression stage 5 failed."* && "$result" != *"stage 2"* ]]
[[ "$result" == *"Regression suite 30 failed."* ]]
[[ "$result" != *"suite 31"* && "$result" != *"suite 09"* && "$result" != *"suite 7"* && "$result" != *"suite 29"* ]]
