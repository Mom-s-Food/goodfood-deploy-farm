#!/usr/bin/env bash
# Exact string matching matters. Actions expression comparisons ignore case.
set -euo pipefail
if [[ "${PRODUCTION_CUTOVER-}" != true || "${REQUEST-}" != check ]]; then
  echo "::error::Expected verification only with the production cutover enabled." >&2
  exit 1
fi
echo 'mode=checked'
