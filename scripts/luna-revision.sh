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
  release=infra/deploy/prod/release.yaml
  [[ "$(git diff --name-only HEAD^ HEAD)" == "$release" ]]
  [[ -z "$(git diff --summary HEAD^ HEAD)" ]]
  [[ "$(git log -1 --format='%(trailers:key=Candidate-Source,valueonly)')" == "$parent" ]]
  # A trailer and path alone cannot distinguish pinning from a config change.
  python3 -I - "$release" <<'PY'
import re
import subprocess
import sys

def masked(ref):
    body = subprocess.check_output(["git", "show", ref + ":" + sys.argv[1]])
    for name, field, value in [
        (b"chart-version", b"tag", rb"[0-9]+\.[0-9]+\.[0-9]+(?:[+-][0-9A-Za-z.-]+)?"),
        (b"api-digest", b"digest", rb"sha256:(?!0{64})[0-9a-f]{64}"),
        (b"worker-digest", b"digest", rb"sha256:(?!0{64})[0-9a-f]{64}"),
    ]:
        pattern = (rb"(?m)^( +" + field + rb""":[ \t]+(["']?))""" + value +
                   rb"(\2[ \t]+# pin:" + name + rb"[ \t]*\r?)$")
        body, count = re.subn(pattern, rb"\1\3", body)
        if count != 1:
            sys.exit(1)
    return body

if masked("HEAD^") != masked("HEAD"):
    sys.exit(1)
PY
  git checkout --quiet --detach "$parent"
fi
[[ "$(digest "$(git rev-parse HEAD)")" == "$REVIEWED_DIGEST" ]]
