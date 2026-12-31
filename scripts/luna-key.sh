#!/usr/bin/env bash
# Check the local bearer header input without sending, printing or rewriting it.
set -euo pipefail
export LC_ALL=C
if [[ -z "${OPENAI_API_KEY:-}" || "$OPENAI_API_KEY" == *[![:graph:]]* ]]; then
  echo "::error::Missing or malformed development key" >&2
  exit 1
fi
