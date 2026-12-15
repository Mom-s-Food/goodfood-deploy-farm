#!/usr/bin/env bash
# Exact string matching matters. Actions expression comparisons ignore case.
set -euo pipefail
case "${PRODUCTION_CUTOVER-}" in
  ''|false) mode=staged ;;
  true) mode=checked ;;
  *) echo "::error::Invalid cutover setting. Delivery blocked." >&2; exit 1 ;;
esac
case "${REQUEST-}" in
  check|validate) ;;
  write)
    if [[ "$mode" != staged ]]; then
      echo "::error::Staging delivery is frozen." >&2
      exit 1
    fi ;;
  *) echo "::error::Unknown delivery request." >&2; exit 1 ;;
esac
printf 'mode=%s\n' "$mode"
