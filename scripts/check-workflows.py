"""Check the public farm's concurrency, time and staging gates offline."""
from pathlib import Path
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
assert deploy["if"] == f"needs.check.outputs.changed == 'true' && ({automatic} || inputs.deploy)"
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
assert steps[-1]["id"] == "budget"
assert steps[-1]["env"]["FARM_DEADLINE"] == "${{ steps.clock.outputs.deadline }}"
assert steps[-1]["run"] == 'python3 scripts/rollout_budget.py >> "$GITHUB_OUTPUT"'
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
assert "github.sha" in lookup["with"]["key"] and "outputs.digest" in lookup["with"]["key"]
phases = [s["run"].split()[-1] for s in steps if s.get("run","").startswith("bash scripts/check-main.sh ")]
assert phases == ["checkout", "safeguards", "contracts", "infrastructure", "release", "unit", "tools", "regression"]
for step in steps[steps.index(lookup)+1:]:
    assert "previous.outputs.cache-hit != 'true'" in step["if"]
publish = workflows["deploy"]["jobs"]["deploy"]["steps"]
assert publish[-2]["run"].endswith("deploy.sh verify")
assert publish[-1]["uses"].startswith("actions/cache/save@")
assert "steps.health.outcome == 'success'" in publish[-1]["if"]
assert "steps.rollout.outputs.pin_digest || inputs.source_digest" in publish[-1]["with"]["key"]
print("Serial workflow and deployment gates passed.")
