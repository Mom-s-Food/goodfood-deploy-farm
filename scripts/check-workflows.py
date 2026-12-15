"""Check the public farm's concurrency, time and cutover gates offline."""
import os
from pathlib import Path
import shutil
import subprocess
import yaml
from rollout_budget import rollout_minutes

workflows = {
    path.stem: yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    for path in Path(".github/workflows").glob("*.yml")
}
for name, workflow in workflows.items():
    lock = workflow["concurrency"]
    # Only a rollout called by verify can use a nested lock. Its caller still
    # owns the farm slot. All standalone dispatches must share the exact key.
    expected_group = "goodfood-farm"
    if name == "deploy":
        expected_group = (
            "${{ github.workflow == '" + workflows["verify"]["name"]
            + "' && 'goodfood-farm-rollout' || 'goodfood-farm' }}"
        )
    assert lock["group"] == expected_group, name
    assert lock["cancel-in-progress"] == "false", name
    for job in workflow["jobs"].values():
        if "runs-on" in job:
            timeout = job["timeout-minutes"]
            assert (timeout.isdigit() and 0 < int(timeout) <= 45) or (
                name == "deploy" and timeout == "${{ inputs.minutes || 45 }}"
            ), name

verify = workflows["verify"]
assert verify["on"]["schedule"] == [{"cron": "24 * * * *"}]
assert verify["on"]["push"] == {
    "branches": ["main"],
    "paths": [".github/workflows/luna.yml", ".github/workflows/verify.yml"],
}
assert set(verify["on"]) == {"schedule", "push", "workflow_dispatch"}
assert verify["on"]["workflow_dispatch"]["inputs"]["deploy"]["default"] == "false"
jobs = verify["jobs"]
assert list(jobs) == ["check", "deploy"]
check, deploy = jobs.values()
assert deploy["needs"] == "check"
automatic = "github.event_name == 'schedule' || github.event_name == 'push'"
assert deploy["if"] == f"needs.check.outputs.mode == 'staged' && needs.check.outputs.changed == 'true' && ({automatic} || inputs.deploy)"
assert check["outputs"]["mode"] == "${{ steps.policy.outputs.mode }}"
assert deploy["with"]["deadline"] == "${{ needs.check.outputs.deadline }}"
assert check["outputs"]["deadline"] == "${{ steps.clock.outputs.deadline }}"
assert workflows["deploy"]["jobs"]["deploy"]["env"]["FARM_DEADLINE"] == "${{ inputs.deadline }}"
assert "minutes" not in workflows["deploy"]["on"]["workflow_dispatch"]["inputs"]
assert deploy["with"]["source_digest"] == "${{ needs.check.outputs.digest }}"
assert int(check["timeout-minutes"]) == 37
assert deploy["with"]["minutes"] == "${{ fromJSON(needs.check.outputs.minutes) }}"
assert check["outputs"]["minutes"] == "${{ steps.budget.outputs.minutes }}"
steps = check["steps"]
assert steps[0]["id"] == "clock" and "date +%s) + 45 * 60" in steps[0]["run"]
budget = next(s for s in steps if s.get("id") == "budget")
assert budget["env"]["FARM_DEADLINE"] == "${{ steps.clock.outputs.deadline }}"
assert budget["run"] == 'python3 scripts/rollout_budget.py >> "$GITHUB_OUTPUT"'
assert "steps.policy.outputs.mode == 'staged'" in budget["if"]
assert rollout_minutes(45 * 60, 22 * 60) == 22
assert rollout_minutes(45 * 60, 31 * 60 + 1) == 12
for elapsed in range(37 * 60 + 1):
    minutes = rollout_minutes(45 * 60, elapsed)
    assert 1 <= minutes <= 44 and elapsed + minutes * 60 + 60 <= 45 * 60
for remaining in (-60, 0, 119, 2701):
    try:
        rollout_minutes(5000, 5000 - remaining)
    except ValueError:
        continue
    raise AssertionError("accepted an invalid or exhausted deadline")
lookup = next(s for s in steps if s.get("id") == "previous")
assert lookup["if"] == automatic
assert lookup["with"]["lookup-only"] == "true"
suffix = "-${{ github.sha }}-${{ steps.select.outputs.digest }}"
assert lookup["with"]["key"] == "${{ steps.policy.outputs.mode }}" + suffix
assert steps[-1]["uses"].startswith("actions/cache/save@")
assert steps[-1]["with"]["key"] == "checked" + suffix
assert steps[-1]["with"]["path"] == lookup["with"]["path"] == "scripts/source-digest.sh"
assert "steps.policy.outputs.mode == 'checked'" in steps[-1]["if"]
assert steps[-2]["with"]["key"] == "tested" + suffix
assert steps[-2]["with"]["path"] == "scripts/source-digest.sh"
assert "steps.policy.outputs.mode == 'staged'" in steps[-2]["if"]
assert "inputs.deploy" in steps[-2]["if"]
phases = [s["run"].split()[-1] for s in steps if s.get("run","").startswith("bash scripts/check-main.sh ")]
assert phases == ["checkout", "safeguards", "contracts", "infrastructure", "release", "unit", "tools", "regression"]
for step in steps[steps.index(lookup)+1:]:
    assert "previous.outputs.cache-hit != 'true'" in step["if"]
publish = workflows["deploy"]["jobs"]["deploy"]["steps"]
assert workflows["deploy"]["on"]["workflow_dispatch"]["inputs"]["validate_only"]["default"] == "true"
for pipeline in (steps, publish):
    policy = next(s for s in pipeline if s.get("id") == "policy")
    assert policy["env"]["PRODUCTION_CUTOVER"] == "${{ vars.PRODUCTION_CUTOVER }}"
    assert pipeline.index(policy) < next(i for i,s in enumerate(pipeline) if "GH_TOKEN" in s.get("env", {}))
    assert policy["run"] == 'bash scripts/delivery-mode.sh >> "$GITHUB_OUTPUT"'
for value, mode in [("", "staged"), ("false", "staged"), ("true", "checked"),
                    ("TRUE", None), ("FALSE", None), (" false", None), ("0", None), ("unknown", None)]:
    for request in ("check", "validate", "write"):
        run = subprocess.run([shutil.which("bash"), "scripts/delivery-mode.sh"], capture_output=True, text=True,
                             env={**os.environ, "PRODUCTION_CUTOVER": value, "REQUEST": request})
        expected = mode is not None and (mode != "checked" or request != "write")
        assert (run.returncode == 0) == expected
        assert run.stdout == (f"mode={mode}\n" if expected else "")
assert policy["env"]["REQUEST"] == "${{ inputs.validate_only && 'validate' || 'write' }}"
verify_digest = next(s for s in publish if s.get("run") == "bash scripts/source-digest.sh verify")
assert verify_digest["env"]["REQUIRE_DIGEST"] == "${{ !inputs.validate_only || inputs.require_digest }}"
tested = next(s for s in publish if s.get("id") == "tested")
assert tested["with"] == {"lookup-only": "true", "path": "scripts/source-digest.sh",
                         "key": "tested-${{ github.sha }}-${{ inputs.source_digest }}"}
assert tested["uses"] == lookup["uses"]
assert tested["if"] == "github.workflow != 'Verify backend main' && !inputs.validate_only"
guard = publish[publish.index(tested)+1]
assert guard["if"] == tested["if"] + " && steps.tested.outputs.cache-hit != 'true'"
assert "exit 1" in guard["run"]
for phase in ("publish", "rollout", "verify"):
    step = next(s for s in publish if s.get("run") == f"bash scripts/deploy.sh {phase}")
    assert publish.index(verify_digest) < publish.index(tested) < publish.index(guard) < publish.index(step)
    assert "steps.policy.outputs.mode == 'staged'" in step["if"] and "!inputs.validate_only" in step["if"]
assert publish[-2]["run"].endswith("deploy.sh verify")
assert publish[-1]["uses"].startswith("actions/cache/save@")
assert "steps.health.outcome == 'success'" in publish[-1]["if"]
assert "steps.rollout.outputs.pin_digest || inputs.source_digest" in publish[-1]["with"]["key"]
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
print("Serial workflow and deployment gates passed.")
