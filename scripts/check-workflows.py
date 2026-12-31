"""Check the public farm's concurrency, time and cutover gates offline."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import yaml

workflows = {
    path.stem: yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    for path in Path(".github/workflows").glob("*.yml")
}
assert set(workflows) == {"verify", "candidate", "test", "luna", "ios", "catalog", "mobile"}
for name, workflow in workflows.items():
    assert workflow["concurrency"] == {"group": "goodfood-farm", "cancel-in-progress": "false"}, name
    assert len(workflow["jobs"]) == 1, name
    for job in workflow["jobs"].values():
        assert job["environment"] == "production", name
        assert "github.ref == 'refs/heads/main'" in job["if"], name
        timeout = job["timeout-minutes"]
        assert timeout.isdigit() and 0 < int(timeout) <= 45, name
        assert "uses" not in job, name

# Check only the offline guard. Never run a live step or inherit credentials here.
paid = [s for s in workflows["luna"]["jobs"]["evaluate"]["steps"]
        if "OPENAI_API_KEY" in s.get("env", {})]
assert len(paid) == 2
assert {s["if"] for s in paid} == {"inputs.live && inputs.quality", "inputs.live && !inputs.quality"}
for step in paid:
    assert step["run"].splitlines()[:2] == ["set -euo pipefail", "bash scripts/luna-key.sh"]
for token in (None, "", " ", " fake", "fake ", "a b", "a\tb", "fake\r\n", "x\x7f", "é", "sample_0.A-b"):
    env = {} if token is None else {"OPENAI_API_KEY": token}
    result = subprocess.run(["bash", "scripts/luna-key.sh"], env=env, capture_output=True)
    valid = token == "sample_0.A-b"
    assert result.returncode == (0 if valid else 1)
    assert result.stdout == b""
    assert result.stderr == (b"" if valid else b"::error::Missing or malformed development key\n")

ios = workflows["ios"]
assert set(ios["on"]) == {"workflow_dispatch"}
intel = ios["on"]["workflow_dispatch"]["inputs"]["intel_runner"]
assert intel["type"] == "boolean" and intel["default"] == "false"
group = ios["on"]["workflow_dispatch"]["inputs"]["test_group"]
assert group["type"] == "choice" and group["default"] == "all"
assert group["options"] == ["all", "1", "2", "3", "2a", "2b", "3a", "3b", "snapshots"]

# Exercise just the input gate, without a checkout, runner tools or credentials.
runner = Path("scripts/ios-test.sh").read_text()
gate = runner[runner.index('task="test"'):runner.index('if [[ "${APP_SMOKE:-false}" == true ]]; then')]
assert 'grep -Fxq "==> iOS package group $group" "$log"' in runner
for selection in [None, *group["options"], "1a", "2c", "3A", " 2a", "3b ", "2a\nother", "2a,2b", "other"]:
    for mode in [None, "APP_SMOKE", "REVIEW_SNAPSHOTS"]:
        env = {} if selection is None else {"GOODFOOD_IOS_TEST_GROUP": selection}
        if mode:
            env[mode] = "true"
        run = subprocess.run(["bash", "-eu", "-c", gate], env=env, capture_output=True, text=True)
        if selection in (None, "all"):
            status, message = 0, ""
        elif mode or selection not in group["options"]:
            status, message = 1, "::error::Choose a package group only for test runs.\n"
        elif selection == "snapshots":
            status, message = 0, "Comparing simulator images\n"
        elif selection.isdigit():
            status, message = 0, f"Package group {selection} of 3\n"
        else:
            status, message = 0, f"Package group {selection}\n"
        assert (run.returncode, run.stdout, run.stderr) == (status, message, ""), (selection, mode)

simulator = ios["jobs"]["simulator"]
test_step, = [s for s in simulator["steps"] if s.get("run") == "bash scripts/ios-test.sh"]
assert test_step["env"]["GOODFOOD_IOS_TEST_GROUP"] == "${{ inputs.test_group }}"
assert ios["permissions"] == {"contents": "read"}
assert ios["jobs"]["simulator"]["runs-on"] == (
    "${{ inputs.intel_runner && !inputs.review_snapshots && 'macos-26-intel' || 'macos-26' }}"
)
subprocess.run([sys.executable, "-IB", "scripts/test_ios_crash.py"], check=True)
subprocess.run([sys.executable, "-IB", "scripts/test_ios_progress.py"], check=True)

verify = workflows["verify"]
assert verify["on"]["schedule"] == [{"cron": "24 * * * *"}]
assert verify["on"]["push"] == {
    "branches": ["main"],
    "paths": [".github/workflows/luna.yml", ".github/workflows/verify.yml"],
}
assert set(verify["on"]) == {"schedule", "push", "workflow_dispatch"}
assert not verify["on"]["workflow_dispatch"]
assert verify["permissions"] == {"contents": "read"}
assert list(verify["jobs"]) == ["check"]
check = verify["jobs"]["check"]
steps = check["steps"]
automatic = "github.event_name == 'schedule' || github.event_name == 'push'"
assert steps[0]["with"]["persist-credentials"] == "false"
policy = steps[1]
assert policy["id"] == "policy"
assert policy["env"] == {"PRODUCTION_CUTOVER": "${{ vars.PRODUCTION_CUTOVER }}", "REQUEST": "check"}
assert policy["run"] == 'bash scripts/delivery-mode.sh >> "$GITHUB_OUTPUT"'
assert "if" not in policy and "continue-on-error" not in policy
assert steps[2]["id"] == "select" and steps[2]["run"] == "bash scripts/source-digest.sh select"
assert all("deploy.sh" not in s.get("run", "").replace("deploy-select-test.sh", "") for s in steps)
assert [s for s in steps if "secrets." in str(s)] == [steps[2], steps[4]]
lookup = next(s for s in steps if s.get("id") == "previous")
assert lookup["if"] == automatic
assert lookup["with"]["lookup-only"] == "true"
suffix = "-${{ github.sha }}-${{ steps.select.outputs.digest }}"
assert lookup["with"]["key"] == "${{ steps.policy.outputs.mode }}" + suffix
assert steps[-1]["uses"].startswith("actions/cache/save@")
assert steps[-1]["with"]["key"] == "checked" + suffix
assert steps[-1]["with"]["path"] == lookup["with"]["path"] == "scripts/source-digest.sh"
assert "steps.policy.outputs.mode == 'checked'" in steps[-1]["if"]
assert sum("actions/cache/save@" in s.get("uses", "") for s in steps) == 1
assert steps[-2]["run"] == "bash scripts/check-main.sh regression"
phases = [s["run"].split()[-1] for s in steps if s.get("run","").startswith("bash scripts/check-main.sh ")]
assert phases == ["checkout", "safeguards", "contracts", "infrastructure", "release", "unit", "tools", "regression"]
for step in steps[steps.index(lookup)+1:]:
    assert "previous.outputs.cache-hit != 'true'" in step["if"]
for value in ("", "false", "true", "TRUE", "FALSE", " true", "0", "unknown"):
    for request in ("check", "validate", "write"):
        run = subprocess.run([shutil.which("bash"), "scripts/delivery-mode.sh"], capture_output=True, text=True,
                             env={**os.environ, "PRODUCTION_CUTOVER": value, "REQUEST": request})
        expected = value == "true" and request == "check"
        assert (run.returncode == 0) == expected
        assert run.stdout == ("mode=checked\n" if expected else "")
candidate = workflows["candidate"]
assert set(candidate["on"]) == {"workflow_dispatch"}
assert candidate["on"]["workflow_dispatch"]["inputs"]["source_digest"]["required"] == "true"
assert candidate["permissions"] == {"contents": "read"}
assert list(candidate["jobs"]) == ["candidate"]
job = candidate["jobs"]["candidate"]
assert job["if"] == "github.ref == 'refs/heads/main' && github.run_attempt == 1"
assert job["runs-on"] == "ubuntu-24.04-arm"
assert job["env"] == {
    "PRODUCTION_CUTOVER": "${{ vars.PRODUCTION_CUTOVER }}",
    "EXPECTED_DIGEST": "${{ inputs.source_digest }}",
    "REQUIRE_DIGEST": "true",
}
chain = job["steps"]
assert chain[0]["with"]["persist-credentials"] == "false"
assert '"$PRODUCTION_CUTOVER" == true' in chain[1]["run"]
assert "REVIEWED_DIGEST:" in chain[1]["run"] and "git/ref/heads/main" in chain[1]["run"]
assert chain[2]["id"] == "checked" and chain[2]["uses"] == lookup["uses"]
assert chain[2]["with"] == {
    "lookup-only": "true", "path": lookup["with"]["path"],
    "key": "checked-${{ github.sha }}-${{ inputs.source_digest }}",
}
assert chain[3]["if"] == "steps.checked.outputs.cache-hit != 'true'"
assert chain[3]["run"] == "exit 1"
assert "bash scripts/candidate-test.sh" in chain[-6]["run"]
assert any("bash scripts/candidate-test.sh" in step.get("run", "") for step in steps)
assert [s["run"] for s in chain[-5:]] == [
    "bash scripts/deploy.sh candidate-select",
    "bash scripts/source-digest.sh verify",
    "bash scripts/deploy.sh candidate-validate",
    "bash scripts/deploy.sh candidate-publish",
    "bash scripts/deploy.sh candidate-pin",
]
assert all("if" not in s and "continue-on-error" not in s for s in chain if s is not chain[3])
assert [s for s in chain if "secrets." in str(s)] == [chain[-5], chain[-2], chain[-1]]

catalog = workflows["catalog"]
assert set(catalog) == {"name", "on", "permissions", "concurrency", "jobs"}
assert set(catalog["on"]) == {"workflow_dispatch"}
inputs = catalog["on"]["workflow_dispatch"]["inputs"]
assert list(inputs) == ["source_digest"]
assert inputs["source_digest"]["required"] == "true" and inputs["source_digest"]["type"] == "string"
assert catalog["permissions"] == {"contents": "read"}
assert list(catalog["jobs"]) == ["catalog"]
task = catalog["jobs"]["catalog"]
assert set(task) == {"if", "runs-on", "timeout-minutes", "environment", "env", "steps"}
assert task["if"] == job["if"] and task["runs-on"] == "ubuntu-24.04-arm"
assert task["env"] == job["env"] and task["timeout-minutes"] == "45"
checkout, guard, install, private, check_pin, run, clean = task["steps"]
assert checkout == chain[0]
assert set(guard) == {"name","env","run"} and guard["env"] == {"GH_TOKEN": "${{ github.token }}"}
assert guard["run"].splitlines() == [
    "set -euo pipefail",
    '[[ "$PRODUCTION_CUTOVER" == true && "$EXPECTED_DIGEST" =~ ^[0-9a-f]{64}$ ]]',
    '[[ "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" == "$GITHUB_SHA" ]]',
    'test "$(uname -m)" = aarch64',
]
assert set(install) == {"name","run"}
assert install["run"].splitlines() == [
    "set -euo pipefail",
    "sudo apt-get update -qq",
    "sudo apt-get install --no-install-recommends -y gcc musl-tools",
    "rustup toolchain install 1.99.1 --profile minimal --target aarch64-unknown-linux-musl --no-self-update",
]
assert set(private) == {"name","env","run"}
assert private["env"] == {"GH_TOKEN": "${{ secrets.PRIVATE_REPO_PAT }}"}
assert private["run"].splitlines() == ["umask 077", "bash scripts/check-main.sh checkout >/dev/null 2>&1"]
assert set(check_pin) == {"name","run"} and check_pin["run"] == "bash scripts/source-digest.sh verify"
assert set(run) == {"name","run"} and run["run"] == "/usr/bin/python3 -IB scripts/catalog.py"
assert set(clean) == {"name","if","run"} and clean["if"] == "always()"
assert clean["run"] == "/usr/bin/python3 -IB scripts/catalog.py --clean"
assert str(catalog).count("secrets.") == 1
subprocess.run([sys.executable, "-IB", "scripts/test_catalog.py"], check=True)
subprocess.run([sys.executable, "-PB", "scripts/test_registry_readback.py"], check=True)

mobile = workflows["mobile"]
assert set(mobile) == set(catalog) and mobile["on"] == catalog["on"]
assert mobile["permissions"] == catalog["permissions"]
assert list(mobile["jobs"]) == ["mobile"]
unit = mobile["jobs"]["mobile"]
assert set(unit) == set(task) and unit["if"] == task["if"]
assert unit["runs-on"] == "ubuntu-24.04" and unit["timeout-minutes"] == "45"
assert unit["env"] == task["env"]
assert str(mobile).count("secrets.") == 1
assert unit["steps"][0] == checkout
assert unit["steps"][2] == {**private, "name": "Select reviewed source", "timeout-minutes":"4"}
assert unit["steps"][3]["run"] == check_pin["run"]
assert unit["steps"][4]["timeout-minutes"] == "38"
assert unit["steps"][-1]["if"] == "always()"
subprocess.run([sys.executable, "-IB", "scripts/test_mobile.py"], check=True)
subprocess.run([sys.executable, "-IB", "scripts/test_job.py"], check=True)
print("Serial workflow and deployment gates passed.")
