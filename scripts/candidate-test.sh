#!/usr/bin/env bash
# Offline only. No network transport, live package commands or repository pushes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export GIT_ALLOW_PROTOCOL=file GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GH_TOKEN=synthetic-account-token PRODUCTION_CUTOVER=true
export FIXTURE="$tmp/private-fixture" RUNNER_TEMP="$tmp/run" GITHUB_OUTPUT="$tmp/output"
export RELEASE_PATH=infra/deploy/prod/release.yaml
unset FARM_DEADLINE
mkdir -p "$FIXTURE"/{infra/deploy/{staging,prod},infra/helm/goodfood,scripts/{ci,lib}}
command git init -qb main "$FIXTURE"
command git -C "$FIXTURE" config core.autocrlf false
commit_fixture() {
  command git -C "$FIXTURE" add .
  command git -C "$FIXTURE" -c user.name=Test -c user.email=test@example.invalid commit -qm "$1"
  export ORIGINAL EXPECTED_DIGEST
  ORIGINAL="$(command git -C "$FIXTURE" rev-parse HEAD)"
  EXPECTED_DIGEST="$(printf %s "$ORIGINAL" | sha256sum | cut -d' ' -f1)"
}

cat >"$FIXTURE/$RELEASE_PATH" <<'EOF'
apiVersion: source.toolkit.fluxcd.io/v1
kind: OCIRepository
metadata:
  name: goodfood-chart
spec:
  ref:
    tag: "0.1.0" # pin:chart-version
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: goodfood
spec:
  suspend: true
  values:
    environment: production
    images:
      api:
        digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa # pin:api-digest
      worker:
        digest: sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb # pin:worker-digest
EOF
echo 'version: 0.2.0' >"$FIXTURE/infra/helm/goodfood/Chart.yaml"
echo 'environment: production' >"$FIXTURE/infra/helm/goodfood/values-prod.yaml"
cat >"$FIXTURE/scripts/ci/check-deploy-pins.sh" <<'EOF'
[[ "$*" == "--env production" && -z "${GH_TOKEN:-}" && -z "${REJECT_PINS:-}" ]] || exit 1
echo private-log-canary
EOF
cat >"$FIXTURE/scripts/lib/pins.py" <<'PY'
import json, os, re, sys
from pathlib import Path
assert not os.getenv("GH_TOKEN")
assert sys.argv[1] == "apply" and sys.argv[3:] == [os.environ["RELEASE_PATH"]]
pins = json.loads(Path(sys.argv[2]).read_bytes())
path = Path(sys.argv[3])
text = re.sub(r'(?m)(: "?)[^" ]+("?) # pin:([\w-]+)$',
              lambda m: m[1]+pins[m[3]]+m[2]+" # pin:"+m[3], path.read_text())
attack = os.getenv("ALTER")
if attack == "activate":
    text = text.replace("suspend: true", "suspend: false")
if attack == "extra":
    text += "# unexpected edit\n"
if attack == "swap":
    text = text.replace(pins["api-digest"], pins["worker-digest"])
if attack == "staging":
    Path("infra/deploy/staging/release.yaml").write_text("unexpected")
path.write_bytes(text.encode())
print("private-log-canary")
PY
commit_fixture source
echo unchanged >"$FIXTURE/infra/deploy/staging/release.yaml"
commit_fixture $'staging pins\n\nSource-Commit: '"$ORIGINAL"
cp "$FIXTURE/$RELEASE_PATH" "$tmp/original.yaml"

# Intercept Git transport before any credential helper or push can run.
git() {
  case " $* " in
    *" clone "*)
      [[ "${!#}" == "$RUNNER_TEMP/goodfood/source" ]] || return 1
      command git clone -q --no-local --single-branch --depth 1 --branch main \
        --config core.autocrlf=false "$FIXTURE" "${!#}"
      ;;
    *" push "*)
      [[ "$*" == *"push origin HEAD:refs/heads/main" && "$*" != *force* ]] || return 1
      [[ "$(command git rev-parse HEAD^)" == "$ORIGINAL" ]] || return 1
      echo pushed >>"$RUNNER_TEMP/push"
      ;;
    *) command git "$@" ;;
  esac
}
gh() {
  case "$*" in
    'api repos/Mom-s-Food/goodfood-main/git/ref/heads/main --jq .object.sha')
      printf '%s\n' "${TIP:-$ORIGINAL}" ;;
    'api user --jq .login') echo synthetic ;;
    *) return 1 ;;
  esac
}
helm() {
  case "$1" in
    lint) [[ -z "${GH_TOKEN:-}" ]] ;;
    registry) cat >/dev/null ;;
    show) echo 'private-log-canary' ;;
    *) return 1 ;;
  esac
}
docker() {
  case "$1" in
    login) cat >/dev/null ;;
    logout) return 0 ;;
    buildx)
      [[ -z "${GH_TOKEN:-}" && "$2" == bake ]] || return 1
      if [[ "$*" == *" --print" ]]; then
        jq -e --arg commit "$ORIGINAL" 'all(.target[]; .args.SERVER_VERSION == $commit and .platforms == ["linux/arm64"])' "$4"
      elif [[ "$*" == *" --push --metadata-file "* ]]; then
        echo published >>"$RUNNER_TEMP/publish"
        printf '{"api":{"containerimage.digest":"sha256:%064d"},"worker":{"containerimage.digest":"sha256:%064d"}}\n' 1 2 >"${!#}"
      else
        return 1
      fi
      ;;
    *) return 1 ;;
  esac
}
export -f git gh helm docker
phase() {
  local expected="$1" action="$2" status=pass
  bash scripts/deploy.sh "candidate-$action" >"$tmp/log" 2>&1 || status=fail
  if grep -Fq -e "$ORIGINAL" -e "$GH_TOKEN" -e "$tmp" -e private-log-canary "$tmp/log"; then
    echo 'Private metadata in the helper log.' >&2
    exit 1
  fi
  [[ "$status" == "$expected" ]] || { echo "Unexpected $action result, wanted $expected." >&2; exit 1; }
}
source_dir="$RUNNER_TEMP/goodfood/source"
state="$RUNNER_TEMP/goodfood"
for action in select validate publish pin; do
  PRODUCTION_CUTOVER=false phase fail "$action"
  PRODUCTION_CUTOVER=TRUE phase fail "$action"
  EXPECTED_DIGEST=invalid phase fail "$action"
done
test ! -e "$source_dir"
phase pass select
test "$(cat "$state/commit")" = "$ORIGINAL"
different="$(printf other | sha256sum | cut -d' ' -f1)"
EXPECTED_DIGEST="$different" phase fail validate
REJECT_PINS=1 phase fail validate
phase fail publish
phase fail pin
phase pass validate
EXPECTED_DIGEST="$different" phase fail publish
TIP=stale phase fail publish
cp "$state/bake.json" "$tmp/bake"
echo '{}' >"$state/bake.json"
phase fail publish
cp "$tmp/bake" "$state/bake.json"
test ! -e "$RUNNER_TEMP/publish"
phase pass publish
test "$(cat "$RUNNER_TEMP/publish")" = published
EXPECTED_DIGEST="$different" phase fail pin
TIP=stale phase fail pin
cp "$state/pins.json" "$tmp/pins"
echo '{}' >"$state/pins.json"
phase fail pin
cp "$tmp/pins" "$state/pins.json"
for attack in activate extra swap staging; do
  ALTER="$attack" phase fail pin
  command git -C "$source_dir" restore --worktree --staged --source=HEAD -- infra/deploy
done
test ! -e "$RUNNER_TEMP/push"
phase pass pin
test "$(cat "$RUNNER_TEMP/push")" = pushed
test "$(command git -C "$source_dir" log -1 --format='%(trailers:key=Candidate-Source,valueonly)')" = "$ORIGINAL"
test "$(command git -C "$source_dir" diff HEAD^ HEAD --name-only)" = "$RELEASE_PATH"
grep -qx '  suspend: true' "$source_dir/$RELEASE_PATH"
grep -q 'tag: "0.2.0"' "$source_dir/$RELEASE_PATH"
test "$(cat "$source_dir/infra/deploy/staging/release.yaml")" = unchanged
phase fail pin

for replacement in false '"true"' 'true\n  suspend: true'; do
  RUNNER_TEMP="$(mktemp -d "$tmp/bad.XXXXXX")"
  sed "s/suspend: true/suspend: $replacement/" "$tmp/original.yaml" >"$FIXTURE/$RELEASE_PATH"
  commit_fixture invalid
  phase pass select
  phase fail validate
  test ! -e "$RUNNER_TEMP/publish"
done
echo "Suspended candidate checks passed."
