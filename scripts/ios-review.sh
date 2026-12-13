#!/usr/bin/env bash
set -euo pipefail
exec 3>&1
exec >/dev/null 2>&1
trap 'echo "::error::Could not save private simulator candidates." >&3' ERR
test -f "$RUNNER_TEMP/ios-review-ready"
cd "$RUNNER_TEMP/goodfood/source"
repo=Mom-s-Food/goodfood-main
test "$(gh api "repos/$repo" --jq .private)" = true
test "$(git rev-parse HEAD)" = "$(git rev-parse refs/remotes/origin/main)"
git reset --quiet HEAD
git add -- ':(glob)ios/Packages/GoodFoodKit/Tests/**/__Snapshots__/**/*.png'
if git diff --cached --quiet; then
  echo "No candidate image changes." >&3
  exit 0
fi
git -c user.name='goodfood-deploy-farm[bot]' -c user.email='goodfood-deploy-farm[bot]@users.noreply.github.com' \
  commit -m "Review simulator snapshot candidates [skip ci]"
GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
  push "https://github.com/$repo.git" "HEAD:refs/heads/ios-review/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
echo "Saved candidate images on the private review branch." >&3
