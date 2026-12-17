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
assert set(workflows) == {"verify", "candidate", "test", "luna", "ios"}
for name, workflow in workflows.items():
    assert workflow["concurrency"] == {"group": "goodfood-farm", "cancel-in-progress": "false"}, name
    assert len(workflow["jobs"]) == 1, name
    for job in workflow["jobs"].values():
        assert job["environment"] == "production", name
        assert "github.ref == 'refs/heads/main'" in job["if"], name
        timeout = job["timeout-minutes"]
        assert timeout.isdigit() and 0 < int(timeout) <= 45, name
        assert "uses" not in job, name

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
subprocess.run([sys.executable, "-PB", "scripts/test_registry_readback.py"], check=True)
print("Serial workflow and deployment gates passed.")
