#!/usr/bin/env bash
set -Eeuo pipefail

# Count runner handoff time against the caller's total budget.
if [[ -n "${FARM_DEADLINE:-}" ]]; then
  [[ "$FARM_DEADLINE" =~ ^[0-9]{10}$ ]] || exit 1
  remaining=$((FARM_DEADLINE - $(date +%s)))
  if (( remaining <= 5 )); then
    echo "::error::The staging run has reached its time limit."
    exit 124
  fi
  unset FARM_DEADLINE
  exec timeout --kill-after=5s "$((remaining - 5))" bash "$0" "$@"
fi

state="$RUNNER_TEMP/goodfood"
source_repo=Mom-s-Food/goodfood-main
image_base=ghcr.io/mom-s-food/goodfood-main
release=infra/deploy/staging/release.yaml
phase="${1:-unknown}"

# Actions logs are public. Keep private repository output and build metadata
# on the temporary runner, and report only the phase that passed or failed.
exec 3>&1
exec >/dev/null 2>&1
trap 'echo "::error::Backend deployment failed during $phase." >&3' ERR

fail() {
  echo "::error::$1" >&3
  exit 1
}

git_authenticated() {
  GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' "$@"
}

select_source() {
  [[ -n "${GH_TOKEN:-}" ]] || fail "Configure PRIVATE_REPO_PAT in the staging environment."
  mkdir -p "$state"
  git_authenticated clone --quiet --single-branch --branch main --depth 2 \
    "https://github.com/$source_repo.git" "$state/source"
  cd "$state/source"
  git rev-parse HEAD > "$state/commit"

  # A successful GitOps update is the new tip of main. A retry of that
  # deployment should verify the rollout instead of building the pin commit.
  local commit deployed message
  commit="$(cat "$state/commit")"
  deployed="$(git log -1 --format='%(trailers:key=Source-Commit,valueonly)')"
  if [[ "$deployed" =~ ^[0-9a-f]{40}$ ]] &&
     [[ "$(git rev-parse HEAD^)" == "$deployed" ]] &&
     [[ "$(git diff --name-only HEAD^ HEAD)" == "$release" ]]; then
    printf '%s\n' "$deployed" > "$state/commit"
    echo 'verify=true' >> "$GITHUB_OUTPUT"
    echo "The current release is already pinned. Checking staging." >&3
    return
  fi

  # Compare every change since the pinned source. Node infrastructure and
  # offline validation do not enter the images or application Helm package.
  if message="$(gh api -X GET "repos/$source_repo/commits" -f sha="$commit" -f path="$release" \
       -f per_page=1 --jq '.[0].commit.message // empty')" &&
     deployed="$(printf '%s\n' "$message" | git interpret-trailers --parse | sed -n 's/^Source-Commit: //p')" &&
     [[ "$deployed" =~ ^[0-9a-f]{40}$ ]] &&
     (git cat-file -e "$deployed^{commit}" || git_authenticated fetch --quiet --depth=1 origin "$deployed") &&
     git diff --quiet "$deployed" "$commit" -- . ':(exclude)android/' ':(exclude)ios/' ':(exclude)docs/' \
       ':(exclude)tests/' ':(exclude)scripts/ci/' \
       ':(exclude)scripts/deploy/deploy.sh' ':(exclude)scripts/deploy/deploy_test.sh' \
       ':(exclude)scripts/lib/release-pr.sh' ':(exclude)scripts/lib/pins.py' ':(exclude)scripts/lib/test_pins.py' \
       ':(exclude,glob)backend/crates/*/tests/**' ':(exclude)scripts/test/staging-regressions.sh' \
       ':(exclude)backend/crates/evals/src/' ':(exclude)backend/crates/evals/README.md' \
       ':(exclude)backend/crates/evals/.gitattributes' \
       ':(exclude)infra/tofu/' ':(exclude)infra/helm/platform/' ':(exclude)scripts/validation/' \
       ':(exclude).github/workflows/ci.yml' ':(exclude).github/workflows/farm-dispatch.yml' ":(exclude)$release"; then
    printf '%s\n' "$deployed" > "$state/commit"
    echo 'verify=true' >> "$GITHUB_OUTPUT"
    echo "The backend inputs match the pinned release. Checking staging." >&3
    return
  fi
  echo 'deploy=true' >> "$GITHUB_OUTPUT"
}

validate() {
  if [[ "$phase" == candidate-validate ]]; then
    bash scripts/ci/check-deploy-pins.sh --env production
    helm lint infra/helm/goodfood -f infra/helm/goodfood/values-prod.yaml
  else
    bash scripts/ci/check-deploy-pins.sh --env staging
    helm lint infra/helm/goodfood
  fi

  # Bake both targets in a single BuildKit solve so the common Rust build
  # graph is shared. Use the native runner and publish only ARM64.
  jq -n --arg image "$image_base" --arg commit "$(cat "$state/commit")" '
    {group: {default: {targets: ["api", "worker"]}},
     target: (["api", "worker"] | map(. as $kind | {
       key: $kind, value: {
         context: ".", dockerfile: "backend/Dockerfile", target: $kind,
         platforms: ["linux/arm64"], args: {SERVER_VERSION: $commit},
         tags: ["\($image)/\($kind):\($commit)"],
         attest: ["type=provenance,mode=min", "type=sbom"]
       }
     }) | from_entries)}
  ' > "$state/bake.json"
  docker buildx bake --file "$state/bake.json" --print
}

publish() {
  local version chart chart_error kind
  version="$(awk '/^version: / {print $2}' infra/helm/goodfood/Chart.yaml)"
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([+-][0-9A-Za-z.-]+)?$ ]] || fail "Invalid Helm chart version."

  # The token's account owns GHCR access. Keep its registry config on this
  # runner and remove it when publishing finishes.
  export HELM_REGISTRY_CONFIG="$state/helm-registry.json"
  trap 'docker logout ghcr.io >/dev/null 2>&1 || true; rm -f -- "$HELM_REGISTRY_CONFIG"' EXIT
  local publisher
  publisher="$(gh api user --jq .login)" || fail "Could not identify the GHCR publisher."
  printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$publisher" --password-stdin ||
    fail "Docker could not authenticate to GHCR."
  printf '%s' "$GH_TOKEN" | helm registry login ghcr.io --username "$publisher" --password-stdin ||
    fail "Helm could not authenticate to GHCR."
  unset GH_TOKEN

  chart="oci://$image_base/charts"
  local publish_chart=false
  if ! helm show chart "$chart/goodfood" --version "$version" > "$state/chart-check" 2>&1; then
    chart_error="$(cat "$state/chart-check")"
    if [[ "$chart_error" != *'not found'* && "$chart_error" != *'manifest unknown'* ]]; then
      fail "Could not check the existing chart version in GHCR."
    fi
    publish_chart=true
  fi

  echo "Building and publishing both ARM64 images." >&3
  docker buildx bake --file "$state/bake.json" --push --metadata-file "$state/images.json" ||
    fail "BuildKit could not build or publish the backend images."

  if [[ "$publish_chart" == true ]]; then
    echo "Publishing the Helm chart." >&3
    helm package infra/helm/goodfood --destination "$state"
    helm push "$state/goodfood-$version.tgz" "$chart"
  fi

  for kind in api worker; do
    jq -er --arg kind "$kind" '.[$kind]["containerimage.digest"] | select(test("^sha256:[0-9a-f]{64}$"))' \
      "$state/images.json" > "$state/$kind.digest"
  done
  jq -n --arg api "$(cat "$state/api.digest")" --arg worker "$(cat "$state/worker.digest")" \
    --arg chart "$version" '{"api-digest": $api, "worker-digest": $worker, "chart-version": $chart}' > "$state/pins.json"
}

rollout() {
  local commit tip changed
  commit="$(cat "$state/commit")"
  tip="$(gh api "repos/$source_repo/git/ref/heads/main" --jq .object.sha)"
  [[ "$tip" == "$commit" ]] || fail "Backend main advanced during the build. Trigger a new deploy."
  changed="$(python3 -I scripts/lib/pins.py apply "$state/pins.json" "$release")"
  if [[ -n "$changed" ]]; then
    bash scripts/ci/check-deploy-pins.sh --env staging
    git -c user.name='goodfood-deploy-farm[bot]' -c user.email='goodfood-deploy-farm[bot]@users.noreply.github.com' \
      commit --only -m "deploy(staging): ${commit:0:12} [skip ci]" -m "Source-Commit: $commit" -- "$release"
    # A non-fast-forward push rejects updates if main moved after our check.
    git_authenticated push origin HEAD:refs/heads/main
    # Only our own verified pin update may stand in for the tested source.
    local pin_digest
    pin_digest="$(printf %s "$(git rev-parse HEAD)" | sha256sum | cut -d' ' -f1)"
    printf 'pin_digest=%s\n' "$pin_digest" >> "$GITHUB_OUTPUT"
  fi
  echo 'verify=true' >> "$GITHUB_OUTPUT"
}

verify() {
  local commit host url
  commit="$(cat "$state/commit")"
  host="$(awk '/^    ingress:/ { ingress = 1 } ingress && /^      host: / { print $2; exit }' "$release")"
  [[ "$host" =~ ^[a-zA-Z0-9.-]+$ ]] || fail "Could not determine the staging ingress."
  url="https://$host"
  for _ in {1..60}; do
    if curl -fsS --max-time 5 "$url/health" | jq -e --arg sha "$commit" '.serverVersion == $sha' &&
       curl -fsS --max-time 5 "$url/v1/config" |
         jq -e --arg sha "$commit" '.serverVersion == $sha and .environment == "staging"' &&
       curl -fsS --max-time 5 "$url/live" &&
       curl -fsS --max-time 5 "$url/ready"; then
      echo "Staging serves the deployed revision and is ready." >&3
      return
    fi
    sleep 5
  done
  fail "Flux did not serve the deployed revision before the staging health check expired."
}

# This is a separate manual, suspended candidate. Never substitute a previous
# staging source, invoke rollout(), or poll a live environment from these phases.
candidate_source() {
  local helper="$PWD/scripts/source-digest.sh"
  [[ "${PRODUCTION_CUTOVER:-}" == true && "${EXPECTED_DIGEST:-}" =~ ^[0-9a-f]{64}$ ]] ||
    fail "A frozen delivery and an exact verified revision are required."
  release=infra/deploy/prod/release.yaml
  if [[ "$phase" == candidate-select ]]; then
    [[ -n "${GH_TOKEN:-}" && ! -e "$state" ]] || fail "Cannot initialize candidate checkout."
    mkdir -p "$state"
    git_authenticated clone --quiet --config core.autocrlf=false --single-branch --branch main --depth 1 \
      "https://github.com/$source_repo.git" "$state/source"
    git -C "$state/source" rev-parse --verify HEAD > "$state/commit"
  fi
  REQUIRE_DIGEST=true bash "$helper" verify
  cd "$state/source"
  [[ "$(git rev-parse --verify HEAD)" == "$(cat "$state/commit")" ]] ||
    fail "The candidate source changed."
  git status --porcelain --ignored --untracked-files=all > "$state/status"
  [[ ! -s "$state/status" ]] || fail "The candidate checkout is not clean."
}

candidate_tip() {
  local tip
  [[ -n "${GH_TOKEN:-}" ]] || fail "Missing candidate access."
  tip="$(gh api "repos/$source_repo/git/ref/heads/main" --jq .object.sha)"
  [[ "$tip" == "$(cat "$state/commit")" ]] || fail "Private main advanced. Verify the new revision."
}

# Verify the actual YAML fields as well as a byte-for-byte allowlist of the
# three pin substitutions. Keep private values and parser errors off stdout.
candidate_release() (
  unset GH_TOKEN
  python3 -I - "$release" "$state" "$1" <<'PY'
import json
from pathlib import Path
import re
import subprocess
import sys
import yaml

path, state = map(Path, sys.argv[1:3])
mode = sys.argv[3]

def require(ok):
    if not ok:
        raise ValueError("Invalid candidate")

def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out)
        out[key] = value
    return out

class Strict(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return unique(self.construct_pairs(node, deep=deep))

def read_json(name):
    return json.loads((state / name).read_bytes(), object_pairs_hook=unique)

def git(*args):
    return subprocess.check_output(["git", *args])

require(path.is_file() and not path.is_symlink())
source = (state / "commit").read_text().strip()
require(re.fullmatch("[0-9a-f]{40}", source))
before = git("show", source + ":" + path.as_posix())
after = path.read_bytes()
chart, app = yaml.load_all(after, Loader=Strict)
require(chart["kind"] == "OCIRepository" and chart["metadata"]["name"] == "goodfood-chart")
require(app["kind"] == "HelmRelease" and app["metadata"]["name"] == "goodfood")
require(app["spec"]["suspend"] is True)
values = app["spec"]["values"]
require(values["environment"] == "production")
if mode == "before":
    require(after == before)
    sys.exit(0)

pins = read_json("pins.json")
images = read_json("images.json")
expected = {"chart-version": yaml.load(Path("infra/helm/goodfood/Chart.yaml").read_bytes(), Loader=Strict)["version"]}
require(chart["spec"]["ref"]["tag"] == expected["chart-version"])
for kind in ("api", "worker"):
    digest = images[kind]["containerimage.digest"]
    require(re.fullmatch("sha256:[0-9a-f]{64}", digest) and digest != "sha256:" + "0"*64)
    require(values["images"][kind]["digest"] == digest)
    expected[kind + "-digest"] = digest
require(pins == expected)
seen = set()
def replace(match):
    name = match["name"]
    require(name in pins and name not in seen)
    seen.add(name)
    return match["prefix"] + pins[name] + match["suffix"]

pattern = r'''(?m)^(?P<prefix> +(?:tag|digest):[ \t]+(?P<quote>["']?))[^"'\s#]+(?P<suffix>(?P=quote)[ \t]+# pin:(?P<name>[\w-]+)[ \t]*\r?)$'''
allowed = re.sub(pattern, replace, before.decode()).encode()
require(after == allowed and seen == set(pins))
if mode == "committed":
    require(git("rev-parse", "HEAD^").decode().strip() == source)
    require(git("show", "HEAD:" + path.as_posix()) == allowed)
    require(git("diff", "--name-only", source, "HEAD").decode().splitlines() == [path.as_posix()])
    require(not git("diff", "--summary", source, "HEAD"))
PY
)

candidate() {
  candidate_source
  if [[ "$phase" == candidate-select ]]; then return; fi
  candidate_release before
  case "$phase" in
    candidate-validate)
      (unset GH_TOKEN; validate)
      sha256sum "$state/commit" "$state/bake.json" > "$state/validated"
      ;;
    candidate-publish)
      sha256sum --check --strict "$state/validated"
      candidate_tip
      publish
      sha256sum "$state/commit" "$state/images.json" "$state/pins.json" > "$state/published"
      ;;
    candidate-pin)
      sha256sum --check --strict "$state/published"
      candidate_tip
      (
        unset GH_TOKEN
        python3 -I scripts/lib/pins.py apply "$state/pins.json" "$release"
        bash scripts/ci/check-deploy-pins.sh --env production
      )
      candidate_release applied
      git status --porcelain --ignored --untracked-files=all > "$state/status"
      if [[ ! -s "$state/status" ]]; then
        echo "The suspended candidate is already pinned." >&3
        return
      fi
      [[ "$(cat "$state/status")" == " M $release" ]] || fail "Unexpected candidate changes."
      git -c user.name='goodfood-deploy-farm[bot]' -c user.email='goodfood-deploy-farm[bot]@users.noreply.github.com' \
        commit --only -m "deploy(prod): prepare suspended candidate [skip ci]" \
        -m "Candidate-Source: $(cat "$state/commit")" -- "$release"
      candidate_release committed
      candidate_tip
      git_authenticated push origin HEAD:refs/heads/main
      echo "Updated only the suspended production candidate pins." >&3
      ;;
  esac
}

case "$phase" in
  candidate-select|candidate-validate|candidate-publish|candidate-pin) candidate ;;
  select) select_source ;;
  validate|publish|rollout|verify)
    cd "$state/source"
    "$phase"
    ;;
  *) fail "Unknown deployment phase." ;;
esac
