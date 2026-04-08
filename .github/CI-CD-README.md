# CI/CD README

This document explains the GitHub Actions workflows that build, test, and publish images for this repository.

Scripts operator index: [`scripts/README.md`](../scripts/README.md).

## Workflow overview
- **CI (`.github/workflows/ci.yml`)**: uses a layered feedback model:
  - **Quick checks (always)**: lint + unit tests run on every push and pull request.
  - **Heavy checks (conditional)**: integration + dbt checks run only when they are most valuable.
  - **Security checks**: run after quick checks.
- **CD (`.github/workflows/cd.yml`)**: builds and publishes container images to GHCR after the CI workflow completes successfully for push events on `main` or version tags, with Kubernetes deployment jobs for staging and production.
- **Nightly ELT (`.github/workflows/nightly-elt.yml`)**: the single authoritative nightly data pipeline workflow for scheduled ELT execution, artifact capture, and failure notification.


## PR review metadata gate (required)
- CI job `pr_review_metadata` runs on every pull request and fails the workflow if required PR metadata is missing.
- Validation is performed by `scripts/ci/bin/validate_pr_review_fields.sh` against `.github/pull_request_template.md`.
- This gate is mandatory for PR merges; treat failures as blocking and update the PR body before re-running CI.

### If the check fails
1. Open the PR description and keep the required headings exactly as shown in `.github/pull_request_template.md`.
2. Provide a path or `N/A` for each `Reviewed code paths` line.
3. Set `Risk classification` to `Low`, `Medium`, or `High`, and provide a concrete rollback plan (not TODO/TBD).
4. Ensure all required checklist items are checked (`[x]` or `[X]`, spacing is flexible).
5. Re-run CI (push a commit, or use **Re-run jobs** in GitHub Actions).

## Job timeout strategy and expected durations
Timeouts are configured per job in workflow YAML to fail fast on hangs (network stalls, stuck container startup, registry API delays) while still leaving enough room for normal variance.

| Workflow | Job | Timeout (minutes) | Typical duration (minutes) | Rationale |
| --- | --- | ---: | ---: | --- |
| CI (`ci.yml`) | `changes` | 10 | 1-3 | Path-filter/routing logic is lightweight; 10 minutes guards against runner/API anomalies without masking hangs. |
| CI (`ci.yml`) | `lint` | 15 | 4-10 | Lint plus dependency install across matrix Python versions should stay in a short-feedback window. |
| CI (`ci.yml`) | `unit-tests` | 15 | 5-12 | Fast unit scope (no Dockerized services) should complete quickly; 15 minutes allows pip/cache variability. |
| CI (`ci.yml`) | `integration-and-dbt` | 45 | 20-40 | Docker build/startup, integration tests, and dbt deps/run/test are the heaviest CI path and need a broader ceiling. |
| CI (`ci.yml`) | `security` | 15 | 6-14 | lock verification, vulnerability scanning, and SBOM generation are moderate-cost checks with occasional index/network variance. |
| CD (`cd.yml`) | `verify-ci` | 10 | 1-3 | GitHub API lookup for matching CI run should be near-instant; timeout protects against API stalls. |
| CD (`cd.yml`) | `build-and-push-image` | 30 | 15-28 | Image build/push plus Trivy, SBOM generation, signing, and attestations are bounded but compute-heavy. |
| CD (`cd.yml`) | `deploy-staging` | 20 | 8-15 | Kubernetes rollout + health check typically finishes quickly; 20 minutes covers transient cluster delays. |
| CD (`cd.yml`) | `deploy-prod` | 20 | 8-18 | Production rollout mirrors staging with slightly wider real-world variance while still enforcing prompt failure. |
| Nightly ELT (`nightly-elt.yml`) | `nightly-elt` | 60 | 25-55 | Nightly pipeline can absorb larger data/runtime variance; 60 minutes matches nightly SLA expectations. |

Revisit these values quarterly (or after notable incident retros) using workflow run history percentiles (P50/P90/P95) so timeout ceilings remain protective without being overly permissive.

## CI workflow details (`ci.yml`)

### Layer 1: quick feedback (always-on)
**Jobs**
- `lint` (Python matrix: 3.10, 3.11): runs `ruff`, `black`, and `isort`.
- `unit-tests` (Python matrix: 3.10, 3.11): runs fast tests that do not require Dockerized Postgres/dbt (`test_auth_and_rate_limiting.py`, `test_shutdown_and_logging.py`).

**Why this layer exists**
- Keeps PR feedback fast and predictable.
- Demonstrates compatibility testing patterns via a Python version matrix without paying the full integration cost for every commit.

### Layer 2: heavy integration/dbt validation (conditional)
**Jobs**
- `changes`: computes whether heavy checks should run.
- `integration-and-dbt`: builds images, starts Postgres, seeds data, runs integration tests, then runs dbt deps + run + test.

Heavy CI enforces both `dbt run` and `dbt test` to satisfy the data-layer Definition of Done (DoD).

**Heavy job trigger conditions**
Heavy checks run when **any** of the following are true:
1. Nightly schedule event (`schedule`, cron at `0 3 * * *`).
2. Push to `main` (required protection for mainline stability).
3. Pull request has label `ci:full`.
4. Pull request is authored by `dependabot[bot]` (forces heavy validation for dependency updates).
5. Changes touch heavy-scope paths (for example: `dbt/**`, `schema/**`, `scripts/**`, Docker files, and integration/pipeline runtime test files).

If none of those conditions are met, the workflow completes using quick checks + security checks only.

### Security checks
**Jobs**
- `security`: verifies dependency lock determinism, runs `pip-audit`, `bandit`, and Trivy vulnerability scanning, then uploads security reports and a CycloneDX SBOM artifact.

## CI required env vars/secrets
- `GITHUB_TOKEN`: used for repo checkout, artifact uploads, and summaries (default GitHub Actions token).
- `DATABASE_URL` (heavy CI only): points to the local Postgres container.
- dbt host variables (heavy CI only): `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DBT_PROFILES_DIR`.
- No cloud provider credentials are required for this example; the workflow relies on the values above only.

## `.env` tracking policy in CI governance
- Rule: `scripts/ci/rules/governance/check_env_not_tracked.py`.
- Default behavior (**strict mode**): if `.env` is tracked by git, the rule fails (`exit 1`).
- Lenient behavior: set `ALLOW_TRACKED_DOTENV=true` to downgrade tracked `.env` to a warning (`exit 0`).
- Expected usage:
  - Local/demo workflows that intentionally keep a tracked `.env`: set `ALLOW_TRACKED_DOTENV=true`.
  - Enforced CI/release workflows: do **not** set `ALLOW_TRACKED_DOTENV` (or set it false) so tracked `.env` blocks the gate.

## Dependency governance policy
- Canonical policy: `docs/domains/operations/dependency_management_policy.md`
- Deploy input: `requirements.txt`
- Deterministic lock artifact: `requirements.lock` (hash-pinned, generated with `pip-compile`)
- CI lock verification: `scripts/ci/bin/verify_requirements_lock.sh`

## Dependency update security SLAs

Dependabot and other dependency-update PRs should be treated as a security maintenance lane with explicit merge windows based on vulnerability severity.

| Severity | Merge target SLA | Escalation expectation |
| --- | --- | --- |
| Critical | Merge within 24 hours of alert/PR creation | Immediate triage by on-call + platform owner; open incident channel if blocked. |
| High | Merge within 3 calendar days | Escalate to engineering manager if not merged by day 2. |
| Medium | Merge within 14 calendar days | Batch with weekly dependency maintenance if no production exposure. |
| Low | Merge within 30 calendar days | May be grouped into monthly hygiene updates. |

SLA starts when either (a) Dependabot opens the PR or (b) a vulnerability alert is raised for an existing dependency, whichever comes first. If a patch cannot be merged within SLA (for example upstream regression or breaking transitive changes), document risk acceptance in the PR and create a follow-up issue with owner + due date.

### Optional branch protection guidance for dependency PRs

For repositories with strict compliance requirements, enforce dependency-specific merge gates through branch protection/rulesets:

- Require `security` and any code scanning checks (for example Trivy SARIF) to pass before merge.
- Require PR branches to be up to date with `main` before merge so scans run on the latest base.
- Optionally require at least one Code Owner approval for `requirements*.txt`, `pyproject.toml`, lockfiles, and workflow dependency manifests.
- Consider auto-merge only for low-risk updates after required checks pass; keep critical/high updates manually reviewed.

### Branch protection baseline
Configure repository branch protection for `main` with the following minimum policy:

- Require a pull request before merging.
- Require approvals with a minimum reviewer count (recommended: 1 or more based on team policy).
- Dismiss stale pull request approvals when new commits are pushed.
- Require conversation resolution before merging.
- Require status checks to pass before merging.
- Require branches to be up to date before merging.
- (Optional but recommended) Require review from Code Owners.

Set these required status checks (exact names):

- `lint (3.10)`
- `lint (3.11)`
- `unit-tests (3.10)`
- `unit-tests (3.11)`
- `security`
- `integration-and-dbt`

Notes:

- `integration-and-dbt` is conditionally executed by path/label/schedule logic in `ci.yml`; when conditions are not met, GitHub records the job as skipped/neutral, which remains compatible with required-check enforcement while preserving fast feedback for lightweight changes.
- If matrix display names differ in your repository UI (for example, including `python-version:` prefixes), select the exact rendered check names from a recent PR run.


## Nightly ELT (`nightly-elt.yml`) — authoritative nightly workflow
- **Canonical status**: this is the only supported nightly workflow under `.github/workflows/`; the legacy `nightly_pipeline.yml` has been removed to avoid overlapping schedules and duplicate nightly outputs.
- **Trigger**: scheduled nightly run (`0 2 * * *`) with optional manual `workflow_dispatch`.
- **Concurrency**: none configured in the workflow.
- **Execution order**:
  1. Checkout repository.
  2. Set up Python 3.11.
  3. Capture run metadata (`RUN_URL`, `ARTIFACTS_URL`, `COMMIT_SHA`, `ALERT_TS`) into `$GITHUB_ENV`.
  4. Install dependencies with `pip install -r requirements.txt`.
  5. Run nightly entrypoint: `make nightly`.
  6. Collect metadata into `nightly-logs/run-metadata.txt`.
  7. Upload artifacts.
  8. Write a Markdown run summary to `$GITHUB_STEP_SUMMARY`.
  9. On failure, send webhook notification payload to `NIGHTLY_ALERT_WEBHOOK_URL` when configured.
- **Secrets and environment scope**:
  - No GitHub Environment is configured for this workflow.
  - Job-level env sets `DATABASE_URL=postgresql://postgres:postgres@localhost:55432/northwind`.
  - Failure notification uses repository secret `NIGHTLY_ALERT_WEBHOOK_URL`.
- **Artifacts**:
  - artifact name: `nightly-elt-logs`.
  - uploaded path: `nightly-logs/` (includes `run-metadata.txt`).
- **Step summary output**: appends `Status`, `Run URL`, `Artifacts`, `Commit SHA`, and `Timestamp (UTC)` to `$GITHUB_STEP_SUMMARY`.
- **Source of truth**: for current Nightly ELT behavior, always defer to `.github/workflows/nightly-elt.yml`.

## CD workflow details (`cd.yml`)
**Triggers**
- `workflow_run` on completed runs of the `CI` workflow provides the automatic path.
- `workflow_dispatch` provides the manual promotion path.

**Jobs**
- `resolve-trigger`: centralizes trigger classification and outputs a normalized deployment context (source ref, source SHA, image tags, and per-environment deploy booleans).
- `build-and-push-image`: builds the container image and publishes to GHCR (`ghcr.io/<owner>/<repo>`) when `resolve-trigger` marks the run as buildable.
- **Image tags**: refs matching `v*` publish `:<tag>`; other refs publish `:<head-sha>` and `:latest`.
- **Image security outputs** (in `build-and-push-image`):
  - Trivy scans the pushed image digest and uploads SARIF results to GitHub Code Scanning.
  - A CycloneDX SBOM is generated for the pushed digest and uploaded as a workflow artifact.
  - The SBOM is attested against the image digest and pushed to GHCR as a signed attestation.
  - Cosign keyless signing (OIDC) signs the pushed image digest.
  - Build provenance attestation is generated and pushed to GHCR.
- `deploy-staging`: deploys the resolved image tag to staging Kubernetes and verifies rollout + health endpoint.
- `deploy-prod`: deploys the resolved image tag to production Kubernetes and verifies rollout + health endpoint.
- Runtime containers are expected to run non-root (`10001:10001`); deployment manifests should preserve image `USER` defaults or set equivalent pod/container `runAsUser`/`runAsGroup` values explicitly.

**CI gating behavior**
- Automatic CD runs execute only for `workflow_run` events where the upstream CI run has `conclusion == success` and the CI run itself came from a `push` event.
- Automatic image/deploy traceability is pinned to `github.event.workflow_run.head_sha`.
- This eliminates race-prone API polling and relies directly on workflow completion state delivered by GitHub Actions events.

**Manual promotion inputs (`workflow_dispatch`)**
- Manual runs remain intentionally separate from automatic CI-gated runs.
- `promote_to_staging`: when `true`, allows `deploy-staging` to run on a manual dispatch for `main` or `v*` refs. When `false`, staging is skipped.
- `promote_to_prod`: when `true`, allows `deploy-prod` to run on a manual dispatch for `v*` refs. When `false`, production is skipped.

**GitHub Environments and approvals**
- `deploy-staging` targets the `staging` environment and `deploy-prod` targets the `production` environment.
- Use environment protection rules (required reviewers, wait timers, etc.) to gate deployments. When configured, GitHub will pause these jobs until approvals are granted.
- `.github/workflows/cd.yml` is the source of truth for environment bindings and gating behavior; adjust environment names or protection settings there.


### Environment setup checklist
Use this checklist whenever bootstrapping or auditing CD environments in GitHub (**Settings → Environments**):

- [ ] Create or verify both environments: `staging` and `production`.
- [ ] Add required reviewers for each environment (release manager/platform owner group).
- [ ] Optionally add a wait timer and deployment branch/tag restrictions based on release policy.
- [ ] Add all required environment secrets listed below to **both** environments.
- [ ] Ensure `production` secrets point to production namespaces/workloads and are not copied from `staging`.
- [ ] Run a controlled `workflow_dispatch` test and confirm each deploy job pauses for approval before execution.
- [ ] Approve the run and verify Kubernetes deploy + health-check steps can read all environment secrets.

### CD environment secret inventory
| Secret | Required | Used by jobs | Purpose |
| --- | --- | --- | --- |
| `KUBECONFIG` | Yes | `deploy-staging`, `deploy-prod` | Base64-encoded kubeconfig written to `$HOME/.kube/config`. |
| `K8S_NAMESPACE` | Yes | `deploy-staging`, `deploy-prod` | Kubernetes namespace containing the deployment target. |
| `K8S_DEPLOYMENT` | Yes | `deploy-staging`, `deploy-prod` | Kubernetes deployment name updated by `kubectl set image`. |
| `K8S_CONTAINER` | Yes | `deploy-staging`, `deploy-prod` | Container name inside the deployment that receives the new image tag. |
| `HEALTHCHECK_URL` | Yes | `deploy-staging`, `deploy-prod` | Post-rollout endpoint validated with `curl --fail`. |

**Secrets/permissions**
- `GITHUB_TOKEN` with `packages: write` permission is required to authenticate to GHCR.
- `id-token: write` is required for OIDC-based signing and attestations.
- `attestations: write` allows publishing GitHub attestations tied to the image digest.
- `security-events: write` allows uploading Trivy SARIF findings to GitHub Code Scanning.
- No additional cloud provider credentials are required for this example.

## Where to find scan/sign artifacts
- **Code Scanning alerts**: repository **Security → Code scanning alerts** (Trivy SARIF results).
- **Workflow artifacts**: the CD run artifact named `image-security-artifacts-<run_id>` contains `trivy-image.sarif` and `sbom.cyclonedx.json`.
- **Registry-side attestations/signatures**: GHCR stores Cosign signatures and build/SBOM attestations associated with the pushed image digest.

## Production readiness note
CI validates code and data paths, and CD performs Kubernetes rollouts to staging/production. Production readiness still depends on environment protections, secret management, and successful health checks during deployment.

## How to customize
- Adjust the heavy path filters in `ci.yml` to reflect your code ownership and cost profile.
- Add/remove matrix versions based on supported Python versions and runtime policy.
- Tune the `ci:full` label convention (or add additional labels) for reviewer-controlled deep validation.
- Adapt `cd.yml` deployment commands if your target platform is not Kubernetes.
- Add environment-specific secrets using GitHub Environments for staging/production.
- Update the image tag strategy if you prefer semantic versioning only or signed images.


## Dependency automation coverage and dbt package gap
- Dependabot currently covers `docker` (repository root), `pip`, and `github-actions` through `.github/dependabot.yml`.
- This repository does **not** currently define a dbt package manifest (`packages.yml` or `dependencies.yml`), so there are no dbt package pins that Dependabot can parse/update today.
- If dbt packages are introduced later, place them in `dbt/packages.yml` (or `dbt/dependencies.yml`) so dependency updates can be managed explicitly and reviewed in PRs.

### Manual update cadence for dbt dependencies
Until dbt packages are declared in a Dependabot-parsable manifest, use this manual cadence:
1. **Monthly review (first business week):** confirm whether any new dbt package dependencies should be added for project needs.
2. **Quarterly refresh (or before each release):** run `dbt deps --project-dir . --profiles-dir .` locally/in CI and review package release notes for compatibility/security changes.
3. **Change control:** when adding/updating dbt packages, include the package diff and validation evidence (`dbt run` + `dbt test`) in the PR description.
4. **Ownership:** analytics engineering owns this review cadence and can accelerate it when a critical package advisory is published.


## Incident handling
- **Primary triage owner**: Data Platform on-call engineer (or the designated release engineer for that week) is responsible for first response to nightly ELT workflow failures.
- **Secondary escalation**: If a fix is not identified quickly, escalate to the analytics engineering lead and service owner for the impacted domain.
- **SLA expectations**:
  - **Acknowledge** nightly failures within **30 minutes** of alert delivery.
  - **Mitigate or provide an ETA** for restoration within **4 hours**.
  - **Publish a post-incident summary** in the team channel (and linked ticket) by the next business day for recurring or high-severity failures.
- Use the nightly workflow run URL and uploaded artifacts as the source of truth for debugging and stakeholder updates.
- For deployment rollback procedures, approvals, and incident-channel message templates, follow `Guide/runbooks/deployment_rollback.md`.
