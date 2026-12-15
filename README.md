# Good Food backend deploy

All workflows share one farm slot. Main is scheduled for minute 24 each hour (UTC).
Pushing a change to the farm's Luna or verification workflow on main also
starts verification. This covers reviewed revision updates even if GitHub
delays the hourly trigger. The farm selects current application main at
run time. A private-only push still relies on the hourly poll. Both automatic
triggers verify staging after checks pass and skip a previously verified pair of application and farm
revisions. A cache eviction causes a fresh check. Manual runs always recheck.
The cache contains only a public helper file, never private build outputs.

Changes confined to standalone tests, crate integration tests, the regression
runner, release preview and pin helpers, CI and validation scripts, mobile apps, documentation, OpenTofu or
platform manifests still run verification. The
deployment step checks staging against its pinned source and skips publishing
images and charts. Backend and application chart changes since the pinned
source still trigger a build, even when the latest commit changes only tests.

### Temporary hourly fallback

A local Codex check covers private main changes while native hourly events
are missing. Run `python -I scripts/hourly_fallback.py` for a read-only check.
With `--dispatch` it starts the public staging verification workflow only
when the farm is idle and no successful staging cache entry covers the current
application revision. Builds and deployments stay on GitHub. The check reports
`retire` after two distinct successful native scheduled runs since activation.
The local scheduler needs an awake workstation and an authenticated GitHub CLI.

The first runner has up to 37 minutes for repository checks, offline tests and
database regressions. These run in order and reuse the same local Cargo build.
The ARM64 staging job receives the remaining whole minutes under the original
45-minute deadline, reserving one minute for runner handoff. Deployment commands
also enforce the original deadline after queue delays. A failed check prevents publication. The farm
records success only after the staging health check passes. Automatic runs
never call paid AI evaluations or deploy to production.

## Production cutover

The repository Actions variable `PRODUCTION_CUTOVER` controls staging delivery. Leave it unset or use the exact string `false` for the existing schedule and rollout. The exact string `true` freezes staging publication, pin updates and health checks. Every other nonempty value fails closed. Keep this setting at repository scope and avoid environment overrides. The switch never authorizes production delivery.

Drain queued and running jobs before switching. The setting does not revoke access already granted to a runner or change older workflow revisions. Do not rerun older writers during the freeze.

With the freeze enabled, changed main revisions still run the verification suite. The fallback reads the repository variable and requests only verification. It needs repository Variables read access and stops if the variable list is incomplete. Successful checks use a `checked-` cache entry. Staging health uses `staged-`. A successful manual verification with deployment disabled while staging is active saves a separate `tested-` marker. Each key includes the farm revision and exact source digest. Verification markers never count as deployment evidence.

## Suspended production candidate

When the freeze is active, automatic checks still perform verification only.
To prepare production images without a staging rollout, wait for successful
verification of the reviewed private main revision on the current farm main.
Dispatch `candidate.yml` on main with the same 64-character `source_digest`
as the reviewed source in `luna.yml`. Never enter a private commit ID or credential.
The manual job shares the farm lock, runs on ARM64 and stops within 45 minutes.
It requires the exact verification cache entry and checks the private checkout again.
The historical environment name selects existing credentials only.

The job publishes to the existing registry and can update only the three
release pins in the suspended production manifest. It cannot activate traffic.
Check the new private commit and the suspension flag before recording the
candidate. A missing cache entry requires a new verification. If main moves
during publication, review the new source before dispatching again.

## Luna verification

Luna builds the exact commit reviewed in its workflow. When deployment adds
a single staging release pin on top of that commit, the verifier checks the
parent digest, the source trailer and the changed path, then checks out the
reviewed parent. Any other change requires a new reviewed digest.

## Test and deploy one revision

Run [Verify backend main](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/verify.yml) on the farm's main branch. It reads the private main tip once and starts both backend suites. Each runner verifies the same revision before running tests. The optional staging job waits for both suites, then checks the revision again before publishing. If main advances, rerun verification. The existing publication check also prevents updating staging pins if main moves during the build.

```sh
# Run the tests only
gh workflow run verify.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main

# Run tests and deploy the verified revision to staging
gh workflow run verify.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main -f deploy=true
```

The same workflow handles manual and automatic verification. It runs the repository safeguards, contract checks, infrastructure validation, Helm and GitOps checks, offline unit suite, tooling checks and database regressions. Manual verification leaves staging unchanged unless deployment is selected.

## Individual workflows

Targeted tests can pass `-f source_digest="$(printf %s "$(git rev-parse HEAD)" | sha256sum | cut -d' ' -f1)"` from the private checkout. The workflow verifies the selected main tip before running tests. A newer push makes an older request fail the check. This input cannot select another branch or commit. Manual runs can omit it to test the latest main. Both suites share the farm queue.

For the database-free T1 lane, run `gh workflow run test.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main -f suite=unit`. The default regression lane uses PostgreSQL. Neither lane deploys the application.

Run `gh workflow run test.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main` to check the current private main against disposable PostgreSQL before deployment. The [test workflow](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/test.yml) reports numbered suites. Detailed logs stay on the temporary runner. This workflow does not publish images or change staging.

Standalone [Deploy backend](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/deploy.yml) runs on `main` default to validation only, with a 45-minute limit. For staging delivery, prefer the verification workflow with deployment enabled. A standalone write requires a successful manual verification without deployment on the same farm and source revisions, its exact `source_digest`, and `validate_only=false`. Verify again if the marker has expired. Standalone writes are blocked during the freeze.

The workflow builds the API and worker together on a native ARM64 runner and publishes the Helm chart when its version changes. It records the immutable image digests in the private GitOps repository, then waits for Flux on OCI staging to serve the selected revision and pass its health checks. When only mobile or documentation files have changed since the current release, it checks staging using the existing images.

These examples validate inputs only.

```sh
gh workflow run deploy.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main
```

An integration can call the same GitHub REST endpoint. A fine-grained token needs Actions write access to the public farm repository.

```sh
gh api --method POST repos/Mom-s-Food/goodfood-deploy-farm/actions/workflows/deploy.yml/dispatches -f ref=main
```

The `staging` environment requires the existing Good Food `PRIVATE_REPO_PAT` from the shared vault, with access to read and update the private source repository and publish to its GHCR packages. Add it through the [staging environment settings](https://github.com/Mom-s-Food/goodfood-deploy-farm/settings/environments). Private build output stays on the runner.
