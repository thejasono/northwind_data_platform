#!/usr/bin/env python3
"""Fail CI when production manifests use mutable container image references."""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.reporting import report_failures


DEFAULT_MANIFESTS = (
    Path("Dockerfile"),
    Path("docker-compose.prod.yaml"),
)
DISCOVERY_GLOBS = (
    "deploy/**/*.Dockerfile",
    "deploy/**/*.yml",
    "deploy/**/*.yaml",
)
WAIVER_FILE = Path("scripts/ci/config/digest_pin_waivers.json")
LEGACY_WAIVER_FILE = Path("scripts/ci/digest_pin_waivers.json")

FROM_PATTERN = re.compile(
    r"^\s*FROM(?:\s+--[^\s=]+(?:=[^\s]+)?)?\s+([^\s]+)(?:\s+AS\s+([^\s]+))?",
    re.IGNORECASE,
)
IMAGE_PATTERN = re.compile(r"^\s*image:\s*([^\s#]+)", re.IGNORECASE)

class Finding(tuple):
    __slots__ = ()

    @property
    def file(self) -> Path:
        return self[0]

    @property
    def line(self) -> int:
        return self[1]

    @property
    def reference(self) -> str:
        return self[2]

    @property
    def source(self) -> str:
        return self[3]


def make_finding(file: Path, line: int, reference: str, source: str) -> Finding:
    return Finding((file, line, reference, source))


def _clean_reference(raw: str) -> str:
    return raw.strip().strip("\"'")


def _is_variable_reference(reference: str) -> bool:
    return reference.startswith("${")


def _is_digest_pinned(reference: str) -> bool:
    return "@sha256:" in reference


def _is_mutable_external_reference(reference: str, known_stages: set[str]) -> bool:
    if _is_variable_reference(reference):
        return False
    if reference in known_stages:
        return False
    return not _is_digest_pinned(reference)


def _discover_manifests(repo_root: Path) -> list[Path]:
    manifests: set[Path] = set()
    for manifest in DEFAULT_MANIFESTS:
        candidate = repo_root / manifest
        if candidate.exists():
            manifests.add(manifest)
    for pattern in DISCOVERY_GLOBS:
        manifests.update(path.relative_to(repo_root) for path in repo_root.glob(pattern) if path.is_file())
    return sorted(manifests)


def _load_waivers(path: Path, today: date) -> tuple[set[tuple[str, str]], list[str]]:
    if not path.exists():
        return set(), []

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Waiver file must be a JSON array")

    waivers: set[tuple[str, str]] = set()
    errors: list[str] = []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            errors.append(f"Waiver #{index} must be an object")
            continue

        missing = [
            key
            for key in ("file", "reference", "reason", "owner", "expires_on", "ticket")
            if key not in item or not str(item[key]).strip()
        ]
        if missing:
            errors.append(f"Waiver #{index} is missing required fields: {', '.join(missing)}")
            continue

        file_path = str(item["file"]).strip()
        reference = str(item["reference"]).strip()
        owner = str(item["owner"]).strip()
        ticket = str(item["ticket"]).strip()
        expires_on_raw = str(item["expires_on"]).strip()

        try:
            expires_on = date.fromisoformat(expires_on_raw)
        except ValueError:
            errors.append(f"Waiver #{index} ({file_path} -> {reference}) has invalid expires_on '{expires_on_raw}'")
            continue

        if expires_on < today:
            errors.append(
                f"Waiver #{index} ({file_path} -> {reference}) expired on {expires_on.isoformat()}"
            )
            continue

        waiver_key = (file_path, reference)
        if waiver_key in waivers:
            errors.append(f"Waiver #{index} duplicates an existing waiver for {file_path} -> {reference}")
            continue
        waivers.add(waiver_key)

    return waivers, errors


def _scan_manifest(path: Path, display_path: Path) -> list[Finding]:
    findings: list[Finding] = []
    known_stages: set[str] = set()

    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        from_match = FROM_PATTERN.match(line)
        if from_match:
            reference = _clean_reference(from_match.group(1))
            if _is_mutable_external_reference(reference, known_stages):
                findings.append(make_finding(display_path, line_no, reference, "FROM"))
            alias = from_match.group(2)
            if alias:
                known_stages.add(alias)
            continue

        image_match = IMAGE_PATTERN.match(line)
        if image_match:
            reference = _clean_reference(image_match.group(1))
            if _is_mutable_external_reference(reference, known_stages):
                findings.append(make_finding(display_path, line_no, reference, "image"))

    return findings


def main(argv: list[str] | None = None) -> int:
    _ = argv
    repo_root = Path.cwd()

    waiver_path = repo_root / WAIVER_FILE
    if not waiver_path.exists():
        legacy_path = repo_root / LEGACY_WAIVER_FILE
        if legacy_path.exists():
            waiver_path = legacy_path

    try:
        waivers, waiver_errors = _load_waivers(waiver_path, today=date.today())
    except ValueError as exc:
        print(f"Invalid waiver file: {exc}", file=sys.stderr)
        return 1

    if waiver_errors:
        return report_failures(
            "Digest pin waiver policy check",
            waiver_errors,
            "Digest pin waiver policy check passed.",
        )

    manifests = _discover_manifests(repo_root)

    failures: list[Finding] = []
    for manifest in manifests:
        path = repo_root / manifest
        for finding in _scan_manifest(path, manifest):
            waiver_key = (finding.file.as_posix(), finding.reference)
            if waiver_key not in waivers:
                failures.append(finding)

    formatted_failures = [
        (
            f"{failure.file.as_posix()}:{failure.line} [{failure.source}] {failure.reference} "
            "(must include @sha256:... or be explicitly waived)"
        )
        for failure in failures
    ]
    return report_failures(
        "Digest pinning check failed. Mutable image references detected",
        formatted_failures,
        f"Digest pinning check passed across {len(manifests)} manifest(s).",
    )


if __name__ == "__main__":
    raise SystemExit(main())
