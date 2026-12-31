# Good Food production builds

The public farm verifies private main and prepares a suspended production release.
Every workflow shares one concurrency group and runs a single job of at most 45 minutes.
Automatic checks never publish, activate a release or start a paid model evaluation.

## Verify main

The [verification workflow](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/verify.yml)
runs at minute 24 each hour UTC and on changes to the verification or Luna workflow
on main. A private push alone relies on the hourly poll. Automatic runs skip a pair
of farm and source revisions that already passed. A manual run always tests again.

```sh
gh workflow run verify.yml --repo Mom-s-Food/goodfood-deploy-farm --ref main
```

The runner checks safeguards, contracts, infrastructure, Helm, offline units,
tools and disposable PostgreSQL regressions in order. Only a public helper file is
cached under `checked-<farm revision>-<source digest>`. The digest is SHA-256 of
the full lowercase private commit ID without a trailing newline. Keep private commit
IDs, credentials, logs and build outputs out of public artifacts.

## Prepare a suspended candidate

1. Set the reviewed source digest in the Luna workflow. Wait for verification to
   pass on the exact farm revision and private main. If either tip changes, review
   the new source before continuing.
2. Dispatch [Prepare suspended backend candidate](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/candidate.yml)
   on main with the reviewed 64-character `source_digest`. A missing verification
   marker requires new verification.
3. Check the resulting private commit. The native ARM64 runner builds the API and
   worker together, publishes the chart when its version is new, and can change
   only the API digest, worker digest and chart version on the suspended production
   manifest. Verify the operating service separately after controlled activation.

Keep the repository variable `PRODUCTION_CUTOVER` exactly `true`. Verification
and candidate preparation stop if this setting is missing or changed.
The former rollout workflow and its publication commands are retired.
Do not rerun obsolete workflow revisions.

## Manual quality check

Luna defaults to offline validation. With budget approval, a new manual dispatch
with both `live=true` and `quality=true` runs the reviewed source's fixed quality
checks under a single USD 2 cap. Leave all other inputs at their defaults.
The quality path rejects reruns and cannot also start the development sample.
Only numeric aggregates and the final reconciled cost leave the runner.
Both paid paths reject an empty development key or one containing whitespace,
control bytes or non-ASCII characters before starting any requests. This local
check cannot establish that a provider accepts a key.
A missing settlement requires investigation before another paid dispatch.
No model route or production release is approved by this workflow.

High-effort development photos require a fresh dispatch. The evaluator runs one
call at a time and checks spending before each request. It stops starting calls
at USD 1.40, reserving USD 0.60 for the final call within a USD 2 budget.
This comparison does not change the effort used for release checks.

For development photos, the reporter first checks the exact prompt and schema
files against the version ledger. It then checks the report against the prompt
and the whitespace-trimmed schema sent by the evaluator. Both checks must pass
before it prints scores. Keep the spending reservation if the report is missing.

An incomplete full photo run fails the check and reports only the attempt,
retry, availability and metered cost totals. A missing prediction gives no
evidence of food recognition accuracy. The call count includes retries and
can include requests stopped locally by the circuit breaker. New reports
distinguish local rejections, connection failures, timeouts and HTTP error
groups. Only fixed numeric counts that reconcile with the unavailable total
are shown. Older reports omit the breakdown.

Full development reports include aggregate pairing counts when every food-list mismatch has exactly one category. Missing, extra, both and conflict refer to candidate matches. Older or incomplete reports omit this breakdown. Case names and free-form reasons stay on the runner.

Full development reports count distinct cases with shot, item matching,
ingredient and place failures. One case may appear in multiple groups. The
item groups compare returned and expected counts after filtering. Optional
foods and mixed dishes mean a count difference alone cannot identify the
missing food. The counts exclude unrecognized reasons and never change scores.

## Credentials

Restrict the [production environment](https://github.com/Mom-s-Food/goodfood-deploy-farm/settings/environments)
to the main branch. The existing shared `PRIVATE_REPO_PAT` lets the farm read and
update private main and publish its packages. Only the manually requested Luna
check uses `OPENAI_API_KEY_DEV`. Keep application runtime credentials
out of this farm. Keep the cutover variable at repository scope.

## Verify catalog recovery on ARM64

Dispatch [catalog.yml](.github/workflows/catalog.yml) manually on current farm
main with `source_digest` set to the lowercase SHA-256 of the reviewed private
main commit ID, calculated as above. Keep `PRODUCTION_CUTOVER=true`. A new
dispatch is required after any failure. This test needs no candidate publication
or verification cache hit. It uses the shared single-job queue and 45-minute cap.

The private checkout step alone receives the private token. The runner checks
the digest again before running the disposable test with a clean environment,
Rust 1.99.1 and the ARM64 musl target. The driver allows 39 minutes through the full
import. The wrapper stops it after 41 minutes, inside the 45-minute job cap.
Combined output stays in a temporary file. The public summary permits numbered
stage statuses, fixed import failure categories and whole elapsed minute buckets
(0 to 40) for six checkpoints and up to four observed input ordinals. Input
observations can miss short phases and never establish completion. Success
requires stages 1 through 15 in order and exit zero.
A failure identifies the first unfinished stage, or stage 15 on a final error.
The job removes the checkout, saves no artifacts or caches and updates no pins.
This rehearsal cannot verify a production archive or authorize a deployment.

## Other checks

The [test workflow](https://github.com/Mom-s-Food/goodfood-deploy-farm/actions/workflows/test.yml)
runs either the default PostgreSQL regressions or `-f suite=unit`. Supply
`-f source_digest=<digest>` to require the current private tip to match a specific
revision. Neither suite publishes images.

For an independent registry readback, manually dispatch the same test workflow
on current main with `suite=manifests`. Supply `source_digest` as lowercase
SHA-256 of the full current private main commit ID without a trailing newline.
Keep the cutover freeze enabled and use a fresh dispatch. The job uses the
runner's system Python and PyYAML. It reads the suspended production release,
checks each pinned OCI manifest and the single runnable Linux ARM64 configuration
by digest, and rechecks both main revisions. Each entrypoint must match its
role. Both SERVER_VERSION values must match the reviewed source digest in
luna.yml. The corresponding source tags must resolve to the exact pinned
manifest bytes. Run this before advancing the reviewed source. It accepts linked BuildKit
attestation descriptors and permits one credential-free configuration redirect
to the GitHub package CDN. The existing publisher credential can write, but
this helper only uses GET and requests pull scope per image. It neither pulls
layers nor executes private code. Success confirms registry metadata only.

Luna checks out the reviewed source. It accepts one following production pin commit
only if its parent, trailer, file path and pin changes match. It builds the
reviewed parent in that case.

The temporary hourly fallback is retired. Running `python -I scripts/hourly_fallback.py`
checks its status. Only explicit `--dispatch` can request verification before
retirement, when the farm is idle and the exact pair has yet to pass. It cannot
publish images or update pins.

## iOS runner availability

The iOS job uses the standard Apple Silicon runner by default. If capacity
prevents assignment, select `intel_runner` on a fresh manual dispatch to use
the [standard Intel macOS 26 image](https://github.com/actions/runner-images/blob/main/images/macos/macos-26-Readme.md)
for package tests or app smoke. It uses the same Xcode and simulator versions.
Snapshot recording stays on Apple Silicon. Recheck any image differences
on the original architecture before considering a baseline change.

Package verification defaults to the whole suite. If it exceeds the job limit,
run groups 1, 2 and 3 separately. If a group needs splitting, run both
`2a` and `2b` for group 2 or both `3a` and `3b` for group 3. Both parts must
pass to count as the whole group. Use the same source digest and farm
revision for every run. Check each selection and result in the logs before
counting all three groups as complete. Keep the default selection for app
journeys and snapshot recording.

To review screenshots, leave the group at its default and enable
`review_snapshots`. The runner saves candidates only on a private review
branch. After reviewing and applying the intended changes, choose
`test_group=snapshots` with recording disabled to compare those suites.
That comparison alone does not verify the whole package.
