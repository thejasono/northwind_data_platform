#!/usr/bin/env python3
"""Capacity-to-alert mapping hard gate.

What this catches:
- Missing saturation class mappings in docs/domains/operations/capacity_model.md.
- Alert names referenced in docs but absent from prometheus/rules/*.yml.
- Missing runbook references for each saturation class.

What this does not catch:
- Alert expression quality or whether thresholds are tuned correctly.
- Runtime firing behavior in live Prometheus.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

CAPACITY_DOC = Path("docs/domains/operations/capacity_model.md")
RUNBOOK_DOC = Path("docs/domains/operations/runbooks/index.md")

REQUIRED_CLASSES = {
    "API latency saturation",
    "API error budget burn",
    "Readiness/dependency saturation",
    "Rate-limit backend degradation",
}


def _load_capacity_text(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Missing required file: {path}")
    return path.read_text(encoding="utf-8")


def _collect_alert_names(rules_file: Path) -> set[str]:
    text = rules_file.read_text(encoding="utf-8")
    return set(re.findall(r"-\s+alert:\s*([A-Za-z0-9_]+)", text))


def main() -> int:
    failures: list[str] = []
    try:
        capacity_text = _load_capacity_text(CAPACITY_DOC)
        runbook_text = _load_capacity_text(RUNBOOK_DOC)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    mappings: dict[str, dict[str, str | list[str]]] = {}
    for line in capacity_text.splitlines():
        if not line.startswith("| ") or "Prometheus alert" not in capacity_text:
            continue
        if line.startswith("| ---") or line.startswith("| Saturation class"):
            continue
        cols = [col.strip() for col in line.strip("|").split("|")]
        if len(cols) < 5:
            continue
        sat_class, _indicator, alerts_col, rule_file_col, runbook_col = cols[:5]
        alerts = re.findall(r"`([^`]+)`", alerts_col)
        rule_file = re.findall(r"`([^`]+)`", rule_file_col)
        runbook_ref = re.findall(r"`([^`]+)`", runbook_col)
        if sat_class:
            mappings[sat_class] = {
                "alerts": alerts,
                "rule_file": rule_file[0] if rule_file else "",
                "runbook": runbook_ref[0] if runbook_ref else "",
            }

    for sat_class in REQUIRED_CLASSES:
        if sat_class not in mappings:
            failures.append(f"capacity mapping missing saturation class: {sat_class}")
            continue
        mapping = mappings[sat_class]
        alerts = mapping["alerts"]
        if not alerts:
            failures.append(f"{sat_class}: at least one mapped alert is required")

        rule_file = Path(str(mapping["rule_file"]))
        if not rule_file.exists():
            failures.append(
                f"{sat_class}: referenced rule file does not exist: {rule_file}"
            )
        else:
            available = _collect_alert_names(rule_file)
            for alert in alerts:
                if alert not in available:
                    failures.append(
                        f"{sat_class}: mapped alert `{alert}` missing from {rule_file}"
                    )

        runbook_ref = str(mapping["runbook"])
        if not runbook_ref.startswith("docs/domains/operations/runbooks/index.md#"):
            failures.append(
                f"{sat_class}: runbook reference must be docs/domains/operations/runbooks/index.md#<anchor>"
            )
        else:
            anchor = runbook_ref.split("#", 1)[1]
            heading = anchor.replace("-", " ").lower()
            normalized_runbook = re.sub(r"[^a-z0-9]+", " ", runbook_text.lower())
            normalized_heading = re.sub(r"[^a-z0-9]+", " ", heading)
            if normalized_heading.strip() not in normalized_runbook:
                failures.append(
                    f"{sat_class}: runbook anchor not found in docs/domains/operations/runbooks/index.md: {runbook_ref}"
                )

    if failures:
        print("Capacity alert mapping check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("Capacity alert mapping check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
