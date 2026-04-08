#!/usr/bin/env python3
"""Semantic transport policy checker.

What this catches:
- Missing normative clauses in docs/domains/operations/transport_network_policy.md.
- Missing transport security tests in tests/network/test_transport_security.py for proxy behavior and CORS/security-header alignment.

What this does not catch:
- Runtime correctness of ingress/WAF implementations outside this repository.
- Cryptographic quality or certificate provisioning details.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from scripts.ci.lib.reporting import report_failures

POLICY_PATH = Path("docs/domains/operations/transport_network_policy.md")
TRANSPORT_TEST_PATH = Path("tests/network/test_transport_security.py")

REQUIRED_POLICY_PATTERNS = {
    "TLS minimum version requirement": r"tls\s*(minimum|versions?\s+below).*1\.2",
    "trusted proxy source restrictions": r"trusted_proxy_sources|trusted proxy.*restricted",
    "forwarding-header spoofing handling": r"x-forwarded-for|x-real-ip|spoof",
    "gateway/waf limits+deny+rate-limit+bot controls": r"(waf|gateway).*(size limit|deny|rate limit|bot)",
    "CORS constraints": r"cors.*(wildcard|allowed origins)",
    "security-header constraints": r"x-content-type-options|x-frame-options|referrer-policy",
    "https runtime enforcement": r"transport_enforce_https|https.*required",
    "hsts guidance": r"strict-transport-security|hsts",
}

REQUIRED_TEST_NAMES = {
    "trusted proxy disabled": "test_trusted_proxy_disabled_ignores_spoofed_forwarding_headers",
    "trusted proxy enabled": "test_trusted_proxy_enabled_uses_forwarded_for_from_trusted_source",
    "spoofing protections": "test_forwarding_headers_do_not_override_untrusted_source",
    "CORS alignment": "test_cors_headers_when_origin_allowed",
    "security headers": "test_security_headers_added_by_default",
    "https deny": "test_https_required_denies_http_on_non_probe",
    "https trusted proxy allow": "test_https_required_accepts_trusted_forwarded_proto",
}


def _load_transport_text(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Missing required file: {path}")
    return path.read_text(encoding="utf-8")


def main() -> int:
    failures: list[str] = []

    try:
        policy = _load_transport_text(POLICY_PATH).lower()
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    for clause, pattern in REQUIRED_POLICY_PATTERNS.items():
        if not re.search(pattern, policy, flags=re.IGNORECASE | re.DOTALL):
            failures.append(
                f"transport policy missing required clause: {clause}. Update docs/domains/operations/transport_network_policy.md with normative language."
            )

    try:
        tests_source = _load_transport_text(TRANSPORT_TEST_PATH)
    except FileNotFoundError as exc:
        failures.append(str(exc))
        tests_source = ""

    for clause, test_name in REQUIRED_TEST_NAMES.items():
        if f"def {test_name}(" not in tests_source:
            failures.append(
                f"transport test missing for {clause}: expected function `{test_name}` in tests/network/test_transport_security.py"
            )

    return report_failures(
        "Transport policy check",
        failures,
        "Transport policy semantic check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
