# Dependency Management Policy


## Owner
Platform Operations

## Escalation path
Primary: Platform on-call. Secondary: SRE duty manager.

## Detection signals
CI gate failures, production alerts, and operator reports for this workflow.

## First-response commands
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_runtime_contracts`
- `ENV=local DATABASE_URL=postgresql://postgres:postgres@localhost:5432/northwind PYTHONPATH=. python scripts/ci/gates.py gate_security_baseline`

## Mitigation steps
1. Contain impact by pausing deploy/promote actions.
2. Capture failing command output and relevant logs/artifacts.
3. Apply documented remediation in this runbook and re-run validation.

## Post-incident follow-up template
- Incident ID:
- Start/end time (UTC):
- Customer impact summary:
- Root cause:
- Corrective actions:
- Owner and due dates:

## Purpose
This policy defines how dependency versions are updated, locked, scanned, and reviewed for release readiness.

## Source of truth and lock strategy
- `requirements.txt` remains the human-edited set of direct runtime dependencies.
- `requirements.lock` is the deterministic lock artifact generated from `requirements.txt` using `pip-compile` with hashes.
- CI verifies lock determinism by regenerating a temporary lock and failing if it differs from `requirements.lock`.
- Docker/runtime image installs are lockfile-driven and must use the exact command: `pip install --no-cache-dir --require-hashes -r requirements.lock`.

## Container image pinning policy (production)
- All production-targeted images must be immutable digest references (`<image>:<tag>@sha256:<digest>` or `<image>@sha256:<digest>`).
- `Dockerfile` base images must be digest pinned for reproducible builds.
- `docker-compose.prod.yaml` third-party services must be digest pinned (for example `postgres`, `prometheus`, `node_exporter`, `statsd`).
- `APP_IMAGE` is digest-only for production deployment inputs. Tag-only values are prohibited because they are mutable and can drift between rollout and rollback.
- CI enforces this policy via `python scripts/ci/check_digest_pinned_images.py`.

## Digest refresh workflow (safe update procedure)
1. Resolve candidate digests from trusted registries for each pinned image.
2. Update image references in `Dockerfile` and `docker-compose.prod.yaml` in one PR.
3. Validate rendered config and policy checks:
   - `docker compose -f docker-compose.prod.yaml config`
   - `python scripts/ci/check_digest_pinned_images.py`
4. Run relevant test/lint jobs (or full CI) before merge.
5. Record rationale in PR (source registry, prior digest, new digest, and reason such as security patch/CVE remediation).

## Digest review cadence
- Minimum cadence: monthly review of pinned image digests.
- Out-of-band refresh required when:
  - a HIGH/CRITICAL CVE affects a pinned image,
  - a registry revocation/advisory is issued,
  - release engineering requires a runtime/security baseline update.
- Dependabot/automation PRs are acceptable, but human review must verify digest provenance and compatibility.

## Update automation
- Dependabot opens scheduled update PRs for `pip`, `docker`, and `github-actions` ecosystems.
- Python updates are grouped into a weekly maintenance PR lane to reduce update noise and preserve review quality.
- Dependency update PRs must include regenerated `requirements.lock` when `requirements.txt` changes.

## Vulnerability gates
- CI runs dependency vulnerability scans and blocks merge/release by default when HIGH or CRITICAL known vulnerabilities are detected.
- During the monthly maintenance lane, teams may time-box remediation using documented exceptions only when immediate patching is not feasible; each exception must include owner, expiry date, and removal plan.
- CI also publishes machine-readable scan output as artifacts for release review and audit retention.
- Security findings must be triaged before merge; accepted risks require documented exception and owner/date.

## SBOM requirements
- CI generates an artifact-level SBOM (`CycloneDX JSON`) from `requirements.lock` on every run.
- SBOM artifacts are uploaded with vulnerability scan artifacts and retained for release governance evidence.


## Container image digest pinning policy
- Production manifests must use immutable image references pinned by digest (`@sha256:<digest>`).
- This applies to both Docker `FROM` instructions and Compose/manifest `image:` fields.
- CI enforces this using `python scripts/ci/check_digest_pinned_images.py` against:
  - `Dockerfile`
  - `docker-compose.prod.yaml`
  - `deploy/**/*.Dockerfile`, `deploy/**/*.yml`, and `deploy/**/*.yaml`
- Explicit exceptions are allowed only through `scripts/ci/config/digest_pin_waivers.json` with a file path, reference, reason, owner, and expiry date (`YYYY-MM-DD`).

### Remediation when CI fails for mutable image tags
1. Resolve the immutable digest for the intended image tag (for example via `docker buildx imagetools inspect <image:tag>`).
2. Replace mutable references:
   - `FROM python:3.11-slim` -> `FROM python:3.11-slim@sha256:<digest>`
   - `image: postgres:16` -> `image: postgres:16@sha256:<digest>`
3. Re-run the checker locally: `python scripts/ci/check_digest_pinned_images.py`.
4. If immediate pinning is blocked, add a temporary waiver entry in `scripts/ci/config/digest_pin_waivers.json` with a concrete owner and expiry date (`YYYY-MM-DD`), then include a follow-up removal plan in the PR.
5. Remove waivers as soon as digest pinning is implemented.

## Operator workflow
1. Edit `requirements.txt`.
2. Regenerate lock: `make deps-lock`.
3. Validate lock consistency: `make deps-lock-verify`.
4. Commit both files in the same change.

## CI evidence artifacts
- `pip-audit-report` (JSON)
- `trivy-fs-report` (JSON)
- `python-sbom` (CycloneDX JSON)

These artifacts are required inputs for security/release review.

## SMB go-live patch/update routine

### Monthly maintenance workflow
1. Refresh base image digests.
2. Update direct/locked dependencies.
3. Run vulnerability scans (image + Python dependencies), triage findings, and either remediate in-cycle or file a time-boxed documented exception with owner + expiry when remediation cannot complete in the same lane.
4. Run regression test suite before release tagging.

### Severity-based patch SLAs
- Critical: patch within 24h (emergency path).
- High: patch within 7 days.
- Medium: patch within 30 days.
- Low: patch in next scheduled monthly cycle.

### Emergency patch path
- Branch from latest production tag.
- Apply minimal remediating changes.
- Run targeted + smoke regression checks.
- Publish rollback-safe release tag and promote.

### Rollback-safe release tagging
- Release tags must be immutable (`release-YYYYMMDD-N`).
- Preserve previous tag manifest and deployment metadata for one-command rollback.

### Recordkeeping
- Every release update must include risk notes in `docs/domains/platform/changelog.md` and release evidence.
