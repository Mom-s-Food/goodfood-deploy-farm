#!/usr/bin/env bash
# A local two-generation checkout exercises read-only consumers and the Luna pin exception.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export GIT_ALLOW_PROTOCOL=file GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GH_TOKEN=synthetic
unset FARM_DEADLINE
repo="$tmp/remote"
release=infra/deploy/prod/release.yaml
git init -qb main "$repo"
git -C "$repo" config core.autocrlf false
commit() {
  git -C "$repo" add .
  git -C "$repo" -c user.name=Test -c user.email=test@example.invalid commit -qm "$1"
}
mkdir -p "$repo/infra/deploy/prod"
echo older > "$repo/service"
commit first
cat > "$repo/$release" <<'EOF'
    tag: "0.1.0" # pin:chart-version
  suspend: true
    environment: production
        digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa # pin:api-digest
        digest: sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb # pin:worker-digest
EOF
commit source
source_commit="$(git -C "$repo" rev-parse HEAD)"
export REVIEWED_DIGEST
REVIEWED_DIGEST="$(printf %s "$source_commit" | sha256sum | cut -d' ' -f1)"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$repo.insteadOf"
export GIT_CONFIG_VALUE_0=https://github.com/Mom-s-Food/goodfood-main.git
blocked() { echo called >> "$tmp/unexpected"; return 1; }
gh() { blocked; }
docker() { blocked; }
helm() { blocked; }
curl() { blocked; }
export tmp
export -f blocked gh docker helm curl
check() {
  local tip
  tip="$(git -C "$repo" rev-parse HEAD)"
  export RUNNER_TEMP="$tmp/$1" GITHUB_OUTPUT="$tmp/$1.out"
  bash scripts/deploy.sh select >"$tmp/log" 2>&1
  test ! -s "$GITHUB_OUTPUT"
  test ! -s "$tmp/unexpected"
  if grep -Fq -e "$GH_TOKEN" -e "$tip" -e "$tmp" "$tmp/log"; then exit 1; fi
  local checkout="$RUNNER_TEMP/goodfood/source"
  test "$(git -C "$checkout" rev-parse HEAD)" = "$tip"
  test "$(git -C "$checkout" rev-parse refs/remotes/origin/main)" = "$tip"
  test "$(git -C "$checkout" rev-list --count HEAD)" = 2
  if [[ "$2" == accept ]]; then
    bash scripts/luna-revision.sh
    test "$(git -C "$checkout" rev-parse HEAD)" = "$source_commit"
  else
    if bash scripts/luna-revision.sh; then exit 1; fi
    test "$(git -C "$checkout" rev-parse HEAD)" = "$tip"
  fi
}
check exact accept
if REVIEWED_DIGEST=invalid bash scripts/luna-revision.sh; then exit 1; fi
# Legacy publication, rollout and live polling are never valid entry points.
for phase in validate publish rollout verify; do
  if PRODUCTION_CUTOVER=true bash scripts/deploy.sh "$phase" >"$tmp/log" 2>&1; then exit 1; fi
  grep -q 'Unknown deployment phase' "$tmp/log"
done
test ! -s "$tmp/unexpected"
for value in '' false TRUE broken; do
  if PRODUCTION_CUTOVER="$value" REQUEST=check bash scripts/delivery-mode.sh >"$tmp/log" 2>&1; then exit 1; fi
done
for request in '' write validate; do
  if PRODUCTION_CUTOVER=true REQUEST="$request" bash scripts/delivery-mode.sh >"$tmp/log" 2>&1; then exit 1; fi
done
test "$(PRODUCTION_CUTOVER=true REQUEST=check bash scripts/delivery-mode.sh)" = 'mode=checked'
pin() {
  git -C "$repo" reset --hard -q "$source_commit"
  sed -i 's/0\.1\.0/0.2.0/; s/sha256:a/sha256:c/; s/sha256:b/sha256:d/' "$repo/$release"
}
trailer=$'prepare\n\nCandidate-Source: '"$source_commit"
pin
commit "$trailer"
check candidate accept
pin
commit $'prepare\n\nSource-Commit: '"$source_commit"
check wrong-trailer refuse
pin
commit $'prepare\n\nCandidate-Source: 0000000000000000000000000000000000000000'
check wrong-parent refuse
pin
echo extra >>"$repo/service"
commit "$trailer"
check extra-file refuse
pin
sed -i 's/suspend: true/suspend: false/' "$repo/$release"
commit "$trailer"
check activation refuse
pin
sed -i 's/sha256:c/sha256:invalid/' "$repo/$release"
commit "$trailer"
check malformed refuse
git -C "$repo" reset --hard -q "$source_commit"
mkdir -p "$repo/infra/deploy/staging"
echo old >"$repo/infra/deploy/staging/release.yaml"
commit $'legacy\n\nSource-Commit: '"$source_commit"
check old-path refuse
if FARM_DEADLINE=1000000000 bash scripts/deploy.sh select >"$tmp/log"; then exit 1; else test "$?" = 124; fi
echo "Read-only checkout and reviewed revision checks passed."
