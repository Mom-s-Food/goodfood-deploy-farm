#!/usr/bin/env bash
set -euo pipefail

state="$RUNNER_TEMP/goodfood"
source_repo=Mom-s-Food/goodfood-main
image_base=ghcr.io/mom-s-food/goodfood-main
release=infra/deploy/staging/release.yaml

# Actions logs are public. Keep private repository output and build metadata
# on the temporary runner, and report only the phase that passed or failed.
exec 3>&1
exec >/dev/null 2>&1
trap 'echo "::error::Backend deployment failed during $1." >&3' ERR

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
  local deployed
  deployed="$(git log -1 --format='%(trailers:key=Source-Commit,valueonly)')"
  if [[ "$deployed" =~ ^[0-9a-f]{40}$ ]] &&
     [[ "$(git rev-parse HEAD^)" == "$deployed" ]] &&
     [[ "$(git diff --name-only HEAD^ HEAD)" == "$release" ]]; then
    printf '%s\n' "$deployed" > "$state/commit"
    echo 'verify=true' >> "$GITHUB_OUTPUT"
    echo "The current release is already pinned. Checking staging." >&3
    return
  fi
  echo 'deploy=true' >> "$GITHUB_OUTPUT"
}

validate() {
  bash scripts/ci/check-deploy-pins.sh --env staging
  helm lint infra/helm/goodfood
}

publish() {
  local commit version chart chart_error kind
  commit="$(cat "$state/commit")"
  version="$(awk '/^version: / {print $2}' infra/helm/goodfood/Chart.yaml)"
  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([+-][0-9A-Za-z.-]+)?$ ]] || fail "Invalid Helm chart version."

  # The token's account owns GHCR access. Keep its registry config on this
  # runner and remove it when publishing finishes.
  export DOCKER_CONFIG="$state/docker"
  export HELM_REGISTRY_CONFIG="$DOCKER_CONFIG/helm.json"
  mkdir -p "$DOCKER_CONFIG"
  trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
  # Keep the buildx instance selected by setup-buildx-action.
  export BUILDX_CONFIG="${BUILDX_CONFIG:-$HOME/.docker/buildx}"
  local publisher
  publisher="$(gh api user --jq .login)"
  printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$publisher" --password-stdin
  printf '%s' "$GH_TOKEN" | helm registry login ghcr.io --username "$publisher" --password-stdin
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

  # Bake both targets in a single BuildKit solve so the common Rust build
  # graph is shared. Use the native runner and publish only ARM64.
  jq -n --arg image "$image_base" --arg commit "$commit" '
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
  docker buildx bake --file "$state/bake.json" --push --metadata-file "$state/images.json"

  if [[ "$publish_chart" == true ]]; then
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

case "${1:-}" in
  select) select_source ;;
  validate|publish|rollout|verify)
    cd "$state/source"
    "$1"
    ;;
  *) fail "Unknown deployment phase." ;;
esac
