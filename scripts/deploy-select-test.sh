#!/usr/bin/env bash
# Redirect the production clone URL to a throwaway local Git remote.
set -euo pipefail
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
repo="$tmp/remote"
git init -qb main "$repo"
commit() {
  git -C "$repo" add .
  git -C "$repo" -c user.name=Test -c user.email=test@example.invalid commit -qm "$1"
}
mkdir -p "$repo/infra/deploy/staging" "$repo/.github/workflows"
echo initial > "$repo/service"
commit first
export SOURCE
SOURCE="$(git -C "$repo" rev-parse HEAD)"
echo pins > "$repo/infra/deploy/staging/release.yaml"
commit $'publish\n\nSource-Commit: '"$SOURCE"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$repo.insteadOf"
export GIT_CONFIG_VALUE_0=https://github.com/Mom-s-Food/goodfood-main.git
export GIT_ALLOW_PROTOCOL=file GH_TOKEN=synthetic
gh() { printf 'publish\n\nSource-Commit: %s\n' "$SOURCE"; }
export -f gh
check() {
  export RUNNER_TEMP="$tmp/$1" GITHUB_OUTPUT="$tmp/$1.out"
  bash scripts/deploy.sh select
  grep -qx "$2=true" "$GITHUB_OUTPUT"
}
check pins verify
export REVIEWED_DIGEST
REVIEWED_DIGEST="$(printf %s "$SOURCE" | sha256sum | cut -d' ' -f1)"
bash scripts/luna-revision.sh
test "$(git -C "$RUNNER_TEMP/goodfood/source" rev-parse HEAD)" = "$SOURCE"
bash scripts/luna-revision.sh
if REVIEWED_DIGEST=invalid bash scripts/luna-revision.sh; then exit 1; fi
echo checks > "$repo/.github/workflows/ci.yml"
echo dispatch > "$repo/.github/workflows/farm-dispatch.yml"
commit workflows
check workflows verify
if bash scripts/luna-revision.sh; then exit 1; fi
mkdir -p "$repo/tests/api-e2e" "$repo/scripts/ci"
echo test > "$repo/tests/api-e2e/journey.rs"
echo validation > "$repo/scripts/ci/check.sh"
commit checks
check checks verify
test "$(cat "$RUNNER_TEMP/goodfood/commit")" = "$SOURCE"
if bash scripts/luna-revision.sh; then exit 1; fi
mkdir -p "$repo/infra/tofu" "$repo/infra/helm/platform" "$repo/scripts/validation"
echo config > "$repo/infra/tofu/main.tf"
echo config > "$repo/infra/helm/platform/cron.yaml"
echo check > "$repo/scripts/validation/check.sh"
commit operations
check operations verify
test "$(cat "$RUNNER_TEMP/goodfood/commit")" = "$SOURCE"
if bash scripts/luna-revision.sh; then exit 1; fi
mkdir -p "$repo/backend/crates/sample/tests" "$repo/scripts/test"
echo contract > "$repo/backend/crates/sample/tests/contract.rs"
echo regression > "$repo/scripts/test/staging-regressions.sh"
commit integration
check integration verify
test "$(cat "$RUNNER_TEMP/goodfood/commit")" = "$SOURCE"
mkdir -p "$repo/scripts/deploy" "$repo/scripts/lib"
echo preview > "$repo/scripts/deploy/deploy.sh"
echo test > "$repo/scripts/deploy/deploy_test.sh"
echo preview > "$repo/scripts/lib/release-pr.sh"
echo read > "$repo/scripts/lib/pins.py"
echo test > "$repo/scripts/lib/test_pins.py"
commit promotion
check promotion verify
test "$(cat "$RUNNER_TEMP/goodfood/commit")" = "$SOURCE"
mkdir -p "$repo/backend/crates/evals/src"
echo validator > "$repo/backend/crates/evals/src/cli.rs"
echo docs > "$repo/backend/crates/evals/README.md"
echo 'src/example.md -text' > "$repo/backend/crates/evals/.gitattributes"
commit evaluator
check evaluator verify
test "$(cat "$RUNNER_TEMP/goodfood/commit")" = "$SOURCE"
echo dependencies > "$repo/backend/crates/evals/Cargo.toml"
commit dependencies
check dependencies deploy
git -C "$repo" -c user.name=Test -c user.email=test@example.invalid revert --no-edit HEAD >/dev/null
mkdir -p "$repo/backend/crates/sample/src"
echo library > "$repo/backend/crates/sample/src/lib.rs"
echo more >> "$repo/backend/crates/sample/tests/contract.rs"
commit library
check library deploy
git -C "$repo" -c user.name=Test -c user.email=test@example.invalid revert --no-edit HEAD >/dev/null
mkdir -p "$repo/infra/helm/goodfood"
echo chart > "$repo/infra/helm/goodfood/Chart.yaml"
commit chart
check chart deploy
git -C "$repo" -c user.name=Test -c user.email=test@example.invalid revert --no-edit HEAD >/dev/null
check restored verify
echo another >> "$repo/tests/api-e2e/journey.rs"
echo changed > "$repo/service"
commit backend
check backend deploy
if bash scripts/luna-revision.sh; then exit 1; fi
parent="$(git -C "$repo" rev-parse HEAD^)"
REVIEWED_DIGEST="$(printf %s "$parent" | sha256sum | cut -d' ' -f1)"
if bash scripts/luna-revision.sh; then exit 1; fi
echo followup >> "$repo/tests/api-e2e/journey.rs"
commit followup
check followup deploy
parent="$(git -C "$repo" rev-parse HEAD)"
REVIEWED_DIGEST="$(printf %s "$parent" | sha256sum | cut -d' ' -f1)"
mkdir -p "$repo/infra/deploy/prod"
echo pins > "$repo/infra/deploy/prod/release.yaml"
commit $'prepare\n\nCandidate-Source: '"$parent"
check candidate deploy
bash scripts/luna-revision.sh
test "$(git -C "$RUNNER_TEMP/goodfood/source" rev-parse HEAD)" = "$parent"
git -C "$repo" -c user.name=Test -c user.email=test@example.invalid commit --amend -qm $'prepare\n\nSource-Commit: '"$parent"
check wrong-trailer deploy
if bash scripts/luna-revision.sh; then exit 1; fi
if FARM_DEADLINE=1000000000 bash scripts/deploy.sh select >"$tmp/log"; then exit 1; else test "$?" = 124; fi
echo "Rollout selection and expiry checks passed."
