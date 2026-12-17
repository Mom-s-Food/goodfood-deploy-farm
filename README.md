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

## Credentials

Restrict the [production environment](https://github.com/Mom-s-Food/goodfood-deploy-farm/settings/environments)
to the main branch. The existing shared `PRIVATE_REPO_PAT` lets the farm read and
update private main and publish its packages. Only the manually requested Luna
development check uses `OPENAI_API_KEY_DEV`. Keep application runtime credentials
out of this farm. Keep the cutover variable at repository scope.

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
by digest, and rechecks both main revisions. It accepts linked BuildKit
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
