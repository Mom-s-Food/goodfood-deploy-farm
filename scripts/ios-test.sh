#!/usr/bin/env bash
set -euo pipefail

# Keep the build log, source and result bundle on the ephemeral runner.
here="$(cd "$(dirname "$0")" && pwd)"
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
printf 'Source digest '
printf %s "$(git rev-parse HEAD)" | shasum -a 256 | cut -d' ' -f1
export GOODFOOD_IOS_TOOLS="$RUNNER_TEMP/ios-tools"
log="$RUNNER_TEMP/ios-package.log"
# Leave numeric phase evidence even if the runner cancels Xcode at its time limit.
python3 -IB "$here/ios-progress.py" "$GOODFOOD_IOS_TOOLS/reports" --watch 2>/dev/null &
monitor=$!
trap 'kill "$monitor" 2>/dev/null || true' EXIT
status=0
task="test"
if [[ "${REVIEW_SNAPSHOTS:-false}" == true ]]; then task=record-snapshots; fi
group=${GOODFOOD_IOS_TEST_GROUP:-all}
if [[ "$group" != all ]]; then
  [[ "$group" =~ ^(1|[23][ab]?|snapshots)$ && "$task" == test && "${APP_SMOKE:-false}" == false ]] || {
    echo "::error::Choose a package group only for test runs."
    exit 1
  }
  if [[ "$group" == snapshots ]]; then
    echo "Comparing simulator images"
  elif [[ "$group" == [23][ab] ]]; then
    echo "Package group $group"
  else
    echo "Package group $group of 3"
  fi
fi
if [[ "${APP_SMOKE:-false}" == true ]]; then
  [[ "$task" == test ]] || { echo "::error::Choose either recording or app smoke."; exit 1; }
  export MAESTRO_CLI_NO_ANALYTICS=1
  for phase in tools build journeys; do
    echo "Starting iOS $phase"
    bash ios/scripts/ci.sh "$phase" >>"$log" 2>&1 || status=$?
    if [[ "$status" != 0 ]]; then
      echo "::error::iOS $phase failed."
      break
    fi
    echo "Passed iOS $phase"
  done
  report="$GOODFOOD_IOS_TOOLS/reports/maestro.xml"
  if [[ -s "$report" ]]; then
    python3 -I - "$report" <<'PY' || status=1
import json, pathlib, sys, xml.etree.ElementTree as ET
cases = ET.parse(sys.argv[1]).findall(".//testcase")
failed = [n for n, c in enumerate(cases, 1) if any(c.find(t) is not None for t in ("failure", "error", "skipped"))]
print("Simulator journeys", len(cases), "unsuccessful indices", failed)
flows = sorted(pathlib.Path("tests/mobile-e2e/ios").glob("*.yaml"))
for n in failed:
    case = cases[n-1]
    for idx, flow in enumerate(flows, 1):
        if flow.stem != case.get("name"):
            continue
        print("Failed flow", idx)
        message = ET.tostring(case, encoding="unicode")
        for line, text in enumerate(flow.read_text(encoding="utf-8").splitlines(), 1):
            value = text.strip().split('"')
            if len(value) == 3 and len(value[1]) > 4 and value[1] in message:
                print("Matching selector line", line)
for path in pathlib.Path(sys.argv[1]).parent.glob("maestro/**/commands*.json"):
    for idx, flow in enumerate(flows, 1):
        if flow.stem in path.name:
            for n, entry in enumerate(json.loads(path.read_bytes()), 1):
                if entry.get("metadata", {}).get("status") == "FAILED":
                    print("Failed flow and command", idx, n)
sys.exit(1 if failed or not cases else 0)
PY
  else
    status=1
  fi
  if [[ "$status" == 0 ]]; then exit 0; fi
  for reason in 'checksum mismatch' 'resolving the app' 'mock server stopped' 'mock server did not start' 'Maestro wrote no flow results' 'Assertion is false' 'Element not found' 'UnsupportedClassVersionError' 'Could not find or load main class' 'curl: (22)' 'command not found'; do
    if grep -Fqi "$reason" "$log"; then echo "::error::$reason"; fi
  done
else
  bash ios/scripts/ci.sh "$task" >"$log" 2>&1 || status=$?
  if [[ "$task" == record-snapshots || "$group" == snapshots ]]; then
    python3 -IB "$here/ios-progress.py" "$log" --snapshots
  fi
  if [[ "$group" != all ]] && ! grep -Fxq "==> iOS package group $group" "$log"; then
    echo "::error::The source did not select the requested test group."
    status=1
  fi
fi
result="$GOODFOOD_IOS_TOOLS/reports/tests.xcresult"
if [[ "${APP_SMOKE:-false}" == true ]]; then
  : # App builds use the Maestro report instead of the package result bundle.
elif [[ -d "$result" ]]; then
  if [[ "$task" == record-snapshots ]]; then
    if xcrun xcresulttool get test-results summary --path "$result" 2>/dev/null |
      python3 -I -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("totalTestCount", 0) > 0 else 1)'; then
      touch "$RUNNER_TEMP/ios-review-ready"
      echo "Recording is for review only. Run the test workflow separately for verification."
      exit "$status"
    fi
    status=1
  fi
  xcrun xcresulttool get test-results tests --path "$result" 2>/dev/null |
    python3 -I -c '
import hashlib, json, pathlib, re, sys
def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node.get("children", []))
targets = set()
for source in pathlib.Path("ios/Packages/GoodFoodKit/Tests").rglob("*.swift"):
    targets.update(re.findall(r"\.covers\(\"PRIV-02\.2\"\)\)\s+func (\w+)", source.read_text(encoding="utf-8")))
passed = set()
for node in walk(json.load(sys.stdin).get("testNodes", [])):
    if node.get("nodeType") != "Test Case":
        continue
    name = node.get("nodeIdentifier", "").split("/")[-1].split("(")[0]
    if node.get("result") == "Passed" and name in targets:
        passed.add(name)
    if node.get("result") == "Failed":
        print("Failed case", hashlib.sha256(name.encode()).hexdigest()[:12])
print("Policy checks", len(passed), "of", len(targets))
' || status=1
  xcrun xcresulttool get test-results summary --path "$result" 2>/dev/null |
    python3 -I -c '
import hashlib, json, sys
summary = json.load(sys.stdin)
for name in ("totalTestCount", "passedTests", "failedTests", "skippedTests"):
    print(name, int(summary.get(name, 0)))
for failure in summary.get("testFailures", [])[:30]:
    title = failure.get("testName", "").split("(")[0].split(".")[-1]
    message = str(failure.get("failureText", "")).lower()
    kinds = ("time limit", "timed out", "did not finish loading", "never stopped scrolling", "snapshot",
             "expectation failed", "caught error", "crash", "signal", "exited", "cancelled", "requirement failed")
    print("Failed test", hashlib.sha256(title.encode()).hexdigest()[:12],
          next((k for k in kinds if k in message), "other"))
if not summary.get("totalTestCount") or summary.get("failedTests"):
    sys.exit(1)
' || status=1
else
  echo "::error::The simulator run did not produce a result bundle."
  status=1
fi
if [[ "$status" != 0 ]]; then
  for reason in 'Unable to find a destination' 'Could not resolve package' 'command not found' 'SwiftCompile failed' 'No space left' 'Failed to boot' 'failed to install' 'unable to attach' 'test runner exited' 'Failed to build' 'Testing cancelled' 'early unexpected exit' 'failed to start' 'cannot be loaded' 'duplicate output file' 'package resolution' 'failed to load' 'linker command failed' 'missing required module' 'file not found' 'requires a development team' 'could not build' 'Macro expansion' 'Testing failed' 'Stack dump' 'device failed' 'timed out' 'internal error'; do
    if grep -Fqi "$reason" "$log"; then echo "::error::$reason"; fi
  done
  python3 -I "$here/ios-crash.py" "$GOODFOOD_IOS_TOOLS/reports/test.log" \
    "$GOODFOOD_IOS_TOOLS/reports/build.log" "$log"
  python3 -I - "$log" "$GOODFOOD_IOS_TOOLS/reports/test.log" "$GOODFOOD_IOS_TOOLS/reports/build.log" <<'PY'
import hashlib, pathlib, re, sys
seen = set()
for path in map(pathlib.Path, sys.argv[1:]):
    if not path.is_file():
        continue
    lines = path.read_text(errors="replace").splitlines()
    for index, line in enumerate(lines):
        match = re.search(r"([^/\s]+\.swift):(\d+):(\d+):\s*(?:(?:fatal )?error:|Expectation failed|Issue recorded|A snapshot|requirement failed|caught error)", line, re.I)
        if not match:
            continue
        file_id = hashlib.sha256(match[1].encode()).hexdigest()[:12]
        kind = next((k for k in ("cannot find", "does not conform", "cannot convert", "has no member", "unused", "ambiguous", "actor-isolated", "not sendable", "missing argument", "invalid redeclaration", "extra argument", "unavailable", "deprecated", "cannot infer", "cannot be used", "must be declared", "requires that", "unexpected", "expected", "immutable value", "conflicting", "no exact matches", "non-exhaustive", "exhaustive", "cannot be mutated", "isolated", "concurrency", "type-check", "unable to resolve", "not marked", "not allowed") if k in line.lower()), "other")
        seen.add((file_id, int(match[2]), int(match[3]), kind))
        if match[2] == "1" or "macro" in match[1]:
            for nearby in lines[max(0, index-8):index+18]:
                for origin in re.finditer(r"([\w-]+\.swift):(\d+):?(\d*)", nearby):
                    if origin[2] != "1":
                        seen.add((hashlib.sha256(origin[1].encode()).hexdigest()[:12], int(origin[2]), int(origin[3] or 0), "macro context"))
            for reason in ("mutating", "can throw", "throwing", "inout", "noncopyable", "nonisolated", "main actor", "escaping closure", "captures", "does not support", "sending", "private", "try", "await", "cannot call", "operator", "non-sendable", "data races", "generic parameter", "cannot use", "is inaccessible", "is not a member"):
                if reason in line.lower():
                    seen.add((file_id, int(match[2]), int(match[3]), reason))
for item in sorted(seen)[:25]:
    print("Compiler diagnostic", *item)
PY
  exit 1
fi
