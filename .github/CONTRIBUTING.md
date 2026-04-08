# Contributing Guide

Thanks for contributing to the Northwind Data Platform.

## Branch and PR workflow

1. Create a branch from `main` using a focused scope, for example:
   - `feat/<short-description>`
   - `fix/<short-description>`
   - `docs/<short-description>`
2. Keep PRs small and reviewable. Prefer one logical change per PR.
3. Open a pull request using `.github/pull_request_template.md`.
4. Ensure all required checks are green before requesting final review.
5. Squash-merge unless maintainers request a different strategy.

## Required checks

PRs are expected to pass the CI workflow in `.github/workflows/ci.yml`:

- Lint (`ruff`, `black --check`, `isort --check-only`)
- Unit tests
- Security checks (`pip-audit`, `bandit`)
- Integration/dbt checks when triggered by changed paths, labels, schedules, or pushes to `main`

Review `.github/CI-CD-README.md` for full CI/CD behavior and conditional heavy-check rules.

## Dependabot PR reviewer expectations

Reviewers should treat Dependabot PRs as security-sensitive change requests and apply consistent triage and merge standards.

### Triage expectations

1. Confirm severity and exploitability from Dependabot alert metadata (critical/high/medium/low).
2. Identify impacted runtime surface (production path, dev-only tooling, test-only dependency).
3. Verify whether the update is direct or transitive and note affected services/jobs.
4. Label/annotate the PR with priority and due date aligned to the dependency SLA in `.github/CI-CD-README.md`.

### Test depth expectations

- **Critical/high**: run full CI including integration/dbt checks (add `ci:full` label when needed); include any focused smoke test for impacted runtime paths.
- **Medium**: ensure standard required checks pass; run heavier validation when dependency touches database, auth, API client, or build tooling.
- **Low**: required checks are typically sufficient unless release notes indicate behavior changes.

### Merge criteria

- Required status checks must pass.
- No unresolved security findings introduced by the update.
- Changelog/release notes reviewed for breaking changes.
- If blocked, document blocker + mitigation in the PR and link a follow-up issue with owner and target date.
- For critical/high updates, prefer merge as soon as checks pass (do not wait for batch release windows).

## Commit conventions

Use clear, imperative commit messages.

Recommended pattern:

- `<type>: <summary>`

Common types:

- `feat` (new functionality)
- `fix` (bug fixes)
- `docs` (documentation-only changes)
- `refactor` (internal restructuring)
- `test` (tests only)
- `chore` (maintenance)

Examples:

- `docs: add security and support governance docs`
- `fix: handle dbt profile path in nightly runner`

## Local validation commands

Run these before opening or updating a PR:

```bash
make lint
make test
```

For heavier data validation when changing pipeline/dbt behavior:

```bash
make nightly
```

If you do not run one of these commands, explain why in the PR testing section.

## Documentation expectations

- Update docs in the same PR when behavior, interfaces, or workflows change.
- If CI/CD behavior changes, update `.github/CI-CD-README.md`.
- If contributor process changes, update this file.

## Reporting bugs vs asking questions

- Use GitHub Issues for reproducible bugs and feature requests.
- Use the support guidance in `.github/SUPPORT.md` for usage/help questions.
