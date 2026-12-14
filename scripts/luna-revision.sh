#!/usr/bin/env bash
# Never expose private revision IDs or Git diagnostics on the public runner.
set -euo pipefail
exec >/dev/null 2>&1
cd "$RUNNER_TEMP/goodfood/source"
[[ "$REVIEWED_DIGEST" =~ ^[0-9a-f]{64}$ ]]
digest() {
  printf %s "$1" | sha256sum | cut -d' ' -f1
}
if [[ "$(digest "$(git rev-parse HEAD)")" != "$REVIEWED_DIGEST" ]]; then
  # Only the single pin commit produced by deployment may follow the
  # reviewed revision. Build the reviewed tree itself, never the child.
  parent="$(git rev-parse HEAD^)"
  [[ "$(digest "$parent")" == "$REVIEWED_DIGEST" ]]
  [[ "$(git log -1 --format='%P')" == "$parent" ]]
  [[ "$(git log -1 --format='%(trailers:key=Source-Commit,valueonly)')" == "$parent" ]]
  [[ "$(git diff --name-only HEAD^ HEAD)" == infra/deploy/staging/release.yaml ]]
  git checkout --quiet --detach "$parent"
fi
[[ "$(digest "$(git rev-parse HEAD)")" == "$REVIEWED_DIGEST" ]]
