Recommended reading order for .github/

    .github/CI-CD-README.md
    Start here for the high‑level overview of the CI/CD intent, workflow naming, and what each job is supposed to do. It frames the concepts you’ll see in the workflow files.

    .github/workflows/ci.yml
    Read next to understand the CI pipeline end‑to‑end: linting, tests (including Docker + Postgres + dbt), and security scans. This is the most complex workflow and anchors how the repo is validated on push/PR.

    .github/workflows/cd.yml
    Follow with CD to see how images are built/published and how staging/prod promotions are gated. The README references its conditional logic—reading it after CI makes the deploy flow clearer.

    .github/workflows/nightly-elt.yml
    Read this as the single authoritative nightly workflow for scheduled ELT execution. `nightly_pipeline.yml` is intentionally retired so nightly schedules and artifacts are not duplicated.

    .github/dependabot.yml
    Once you understand CI/CD, check automated dependency updates and scheduling. This influences CI behavior (dependency churn, versioning cadence).

    .github/CODEOWNERS
    Defines who approves changes; helpful for understanding PR review requirements for CI/CD files.

    .github/pull_request_template.md
    Shows expected PR metadata/checkboxes; useful when tracing how CI results are reported or required.

    .github/ISSUE_TEMPLATE/
    Skim last for contribution hygiene. These don’t affect CI/CD execution directly but show how CI/CD might be referenced in issues.
