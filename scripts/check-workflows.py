"""Check the public farm's concurrency, time and staging gates offline."""
from pathlib import Path
import yaml

workflows = {
    path.stem: yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    for path in Path(".github/workflows").glob("*.yml")
}
for name, workflow in workflows.items():
    lock = workflow["concurrency"]
    assert "goodfood-farm" in lock["group"], name
    assert lock["cancel-in-progress"] == "false", name
    for job in workflow["jobs"].values():
        if "runs-on" in job:
            timeout = job["timeout-minutes"]
            assert (timeout.isdigit() and 0 < int(timeout) <= 45) or (
                name == "deploy" and timeout == "${{ inputs.minutes || 45 }}"
            ), name

verify = workflows["verify"]
assert verify["on"]["schedule"] == [{"cron": "17 * * * *"}]
jobs = verify["jobs"]
assert list(jobs) == ["check", "deploy"]
check, deploy = jobs.values()
assert deploy["needs"] == "check"
assert "needs.check.outputs.changed == 'true'" in deploy["if"]
assert deploy["with"]["source_digest"] == "${{ needs.check.outputs.digest }}"
assert int(check["timeout-minutes"]) + int(deploy["with"]["minutes"]) <= 45
steps = check["steps"]
lookup = next(s for s in steps if s.get("id") == "previous")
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
