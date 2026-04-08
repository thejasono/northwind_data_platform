from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


@pytest.mark.parametrize(
    "policy_body,test_body,expected_code",
    [
        (
            "# policy\ntrusted proxy only\n",
            "def test_cors_headers_when_origin_allowed():\n    pass\n",
            1,
        ),
        (
            """
        TLS minimum version 1.2 required.
        TRUSTED_PROXY_SOURCES restricted.
        X-Forwarded-For spoof protection.
        WAF size limit deny rate limit bot controls.
        CORS wildcard prohibited and allowed origins explicit.
        X-Content-Type-Options and X-Frame-Options with Referrer-Policy.
        transport_enforce_https runtime https required.
        strict-transport-security hsts enabled.
        """,
            """
        def test_trusted_proxy_disabled_ignores_spoofed_forwarding_headers():
            pass
        def test_trusted_proxy_enabled_uses_forwarded_for_from_trusted_source():
            pass
        def test_forwarding_headers_do_not_override_untrusted_source():
            pass
        def test_cors_headers_when_origin_allowed():
            pass
        def test_security_headers_added_by_default():
            pass
        def test_https_required_denies_http_on_non_probe():
            pass
        def test_https_required_accepts_trusted_forwarded_proto():
            pass
        """,
            0,
        ),
    ],
)
def test_transport_policy_checker(
    tmp_path, monkeypatch, policy_body, test_body, expected_code
):
    checker = load_ci_checker("check_transport_policy.py")
    policy = tmp_path / "transport.md"
    tests_file = tmp_path / "test_transport_security.py"
    policy.write_text(policy_body)
    tests_file.write_text(test_body)

    monkeypatch.setattr(checker, "POLICY_PATH", policy)
    monkeypatch.setattr(checker, "TRANSPORT_TEST_PATH", tests_file)

    code, _ = run_checker_main(checker)
    assert code == expected_code


def test_capacity_mapping_checker_fails_for_missing_alert(tmp_path, monkeypatch):
    checker = load_ci_checker("check_capacity_alert_mapping.py")
    capacity = tmp_path / "capacity.md"
    runbook = tmp_path / "runbook.md"
    rules = tmp_path / "rules.yml"

    capacity.write_text(
        """
| Saturation class | Indicator | Prometheus alert(s) | Rule file | Runbook reference |
| --- | --- | --- | --- | --- |
| API latency saturation | x | `MissingAlert` | `tmp/rules.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| API error budget burn | x | `MissingAlert` | `tmp/rules.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| Readiness/dependency saturation | x | `MissingAlert` | `tmp/rules.yml` | `docs/domains/operations/runbooks/index.md#capacity-budget-response-thresholds` |
| Rate-limit backend degradation | x | `MissingAlert` | `tmp/rules.yml` | `docs/domains/operations/runbooks/index.md#redis-backend-degradationfallback-alerts` |
"""
    )
    runbook.write_text("## capacity budget response thresholds\n")
    rules.write_text("groups:\n- name: x\n  rules:\n    - alert: OtherAlert\n")

    monkeypatch.setattr(checker, "CAPACITY_DOC", capacity)
    monkeypatch.setattr(checker, "RUNBOOK_DOC", runbook)

    cwd = Path.cwd()
    (tmp_path / "tmp").mkdir(exist_ok=True)
    (tmp_path / "tmp/rules.yml").write_text(rules.read_text())
    monkeypatch.chdir(tmp_path)
    try:
        code, _ = run_checker_main(checker)
        assert code == 1
    finally:
        monkeypatch.chdir(cwd)


def test_security_audit_checker(tmp_path):
    checker = load_ci_checker("check_security_audit_events.py")
    bad_file = tmp_path / "bad.py"
    bad_file.write_text(
        """
from app.observability.security_audit import EventType, emit_security_audit_event

def run():
    emit_security_audit_event(EventType.AUTH_MISSING_KEY, outcome='deny')
"""
    )
    assert any(
        "missing required fields" in issue for issue in checker.check_file(bad_file)
    )

    bad_transport = tmp_path / "bad_transport.py"
    bad_transport.write_text(
        """
from app.observability.security_audit import EventType, emit_security_audit_event

def run(route, method, headers):
    emit_security_audit_event(
        EventType.AUTH_INVALID_KEY,
        outcome='deny',
        reason_code='invalid_key',
        route=route,
        method=method,
        actor_type='api_key',
        actor_id_or_role='unknown',
        transport_headers=headers,
    )
"""
    )
    assert any(
        "transport_headers must be provided via redact_headers" in issue
        for issue in checker.check_file(bad_transport)
    )

    ok_file = tmp_path / "ok.py"
    ok_file.write_text(
        """
from app.observability import redact_headers
from app.observability.security_audit import EventType, emit_security_audit_event

def run(route, method, headers):
    emit_security_audit_event(
        EventType.AUTH_INVALID_KEY,
        outcome='deny',
        reason_code='invalid_key',
        route=route,
        method=method,
        actor_type='api_key',
        actor_id_or_role='unknown',
        transport_headers=redact_headers(headers),
    )
"""
    )
    assert checker.check_file(ok_file) == []


class _Dep:
    def __init__(self, name: str):
        self.call = type("C", (), {"__name__": name})


class _Route:
    def __init__(self, path: str, methods: set[str], dep_names: list[str]):
        self.path = path
        self.methods = methods
        self.dependant = type(
            "D", (), {"dependencies": [_Dep(name) for name in dep_names]}
        )


def test_tenant_guardrails_checker(tmp_path, monkeypatch):
    checker = load_ci_checker("check_tenant_guardrails.py")
    repo_dir = tmp_path / "app" / "db" / "repositories"
    routes_dir = tmp_path / "app" / "api" / "routes"
    repo_dir.mkdir(parents=True)
    routes_dir.mkdir(parents=True)

    (repo_dir / "orders.py").write_text(
        "def create_order(auth_context, customer_id):\n    return customer_id\n",
        encoding="utf-8",
    )
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("", encoding="utf-8")

    monkeypatch.setattr(checker, "TARGET_DIRS", [routes_dir, repo_dir])
    monkeypatch.setattr(checker, "EXCEPTIONS_FILE", allowlist)
    code, _ = run_checker_main(checker)
    assert code == 1

    (repo_dir / "orders.py").write_text(
        """
def _require_scope(auth_context, customer_id):
    enforce_scoped_customer_access(auth_context=auth_context, customer_id=customer_id, route='r', action='a')

def _guard_chain(auth_context, customer_id):
    _require_scope(auth_context, customer_id)

def create_order(auth_context, customer_id):
    _guard_chain(auth_context, customer_id)
    return customer_id
""",
        encoding="utf-8",
    )
    code, _ = run_checker_main(checker)
    assert code == 0

    (repo_dir / "orders.py").write_text(
        """
def _helper(auth_context, customer_id):
    return customer_id

def create_order(auth_context, customer_id):
    return _helper(auth_context, customer_id)
""",
        encoding="utf-8",
    )
    code, _ = run_checker_main(checker)
    assert code == 1

    (repo_dir / "orders.py").write_text(
        "def create_order(auth_context, customer_id):\n    return customer_id\n",
        encoding="utf-8",
    )
    allowlist.write_text(
        "app/db/repositories/orders.py|reason-only\n", encoding="utf-8"
    )
    code, _ = run_checker_main(checker)
    assert code == 1


def test_idempotency_checker(tmp_path, monkeypatch):
    checker = load_ci_checker("check_write_idempotency_policy.py")
    exemptions = tmp_path / "exemptions.json"
    exemptions.write_text(
        json.dumps({"idempotency_write_exemptions": []}), encoding="utf-8"
    )

    monkeypatch.setattr(checker, "EXEMPTIONS_FILE", exemptions)
    monkeypatch.setattr(
        checker,
        "iter_routes",
        lambda: [_Route("/api/v1/orders", {"POST"}, ["other_dep"])],
    )
    code, _ = run_checker_main(checker)
    assert code == 1

    exemptions.write_text(
        json.dumps(
            {
                "idempotency_write_exemptions": [
                    {
                        "route": "POST /api/v1/orders",
                        "reason": "streaming callback endpoint",
                        "owner": "api-platform",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    code, _ = run_checker_main(checker)
    assert code == 0
