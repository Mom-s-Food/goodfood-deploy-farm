#!/usr/bin/env bash
set -euo pipefail

# Keep the build log, source and result bundle on the ephemeral runner.
cd "$RUNNER_TEMP/goodfood/source"
version=$(tr -d '[:space:]' < ios/.xcode-version)
[[ "$version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || exit 1
export DEVELOPER_DIR="/Applications/Xcode_$version.app/Contents/Developer"
if [[ ! -d "$DEVELOPER_DIR" ]]; then
  echo "::error::The pinned Xcode installation is missing."
  ls -d /Applications/Xcode*.app
  exit 1
fi
xcodebuild -version
export GOODFOOD_IOS_TOOLS="$RUNNER_TEMP/ios-tools"
log="$RUNNER_TEMP/ios-package.log"
status=0
bash ios/scripts/ci.sh test >"$log" 2>&1 || status=$?
result="$GOODFOOD_IOS_TOOLS/reports/tests.xcresult"
if [[ -d "$result" ]]; then
  xcrun xcresulttool get test-results summary --path "$result" 2>/dev/null |
    python3 -I -c '
import json, sys
summary = json.load(sys.stdin)
for name in ("totalTestCount", "passedTests", "failedTests", "skippedTests"):
    print(name, int(summary.get(name, 0)))
if not summary.get("totalTestCount") or summary.get("failedTests"):
    sys.exit(1)
'
else
  echo "::error::The simulator run did not produce a result bundle."
  status=1
fi
if [[ "$status" != 0 ]]; then
  for reason in 'Unable to find a destination' 'Could not resolve package' 'command not found' 'SwiftCompile failed' 'No space left'; do
    if grep -Fqi "$reason" "$log"; then echo "::error::$reason"; fi
  done
  exit 1
fi
