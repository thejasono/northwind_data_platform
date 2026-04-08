from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_is_client_ip_allowed_matches_ipv4_and_ipv6():
    from app.middleware.transport import _is_client_ip_allowed

    assert _is_client_ip_allowed("192.168.20.42", ["192.168.20.0/24"]) is True
    assert _is_client_ip_allowed("192.168.21.42", ["192.168.20.0/24"]) is False
    assert _is_client_ip_allowed("2001:db8::10", ["2001:db8::/64"]) is True


@pytest.mark.anyio
async def test_enforce_transport_policy_blocks_disallowed_source_when_enabled(monkeypatch):
    from app.middleware import transport as transport_module

    transport_module.settings.api_client_cidr_enforce_enabled = True
    transport_module.settings.api_client_cidr_enforce_on_probes = False
    transport_module.settings.api_allowed_cidrs = ["203.0.113.0/24"]
    transport_module.settings.transport_enforce_https = False

    request = SimpleNamespace(
        url=SimpleNamespace(path="/api/v1/protected/ping", scheme="http"),
        client=SimpleNamespace(host="198.51.100.10"),
        headers={},
    )

    async def _call_next(_request):
        return SimpleNamespace(headers={})

    response = await transport_module.enforce_transport_policy(request, _call_next)

    assert response.status_code == 403
    assert response.body


@pytest.mark.anyio
async def test_enforce_transport_policy_skips_probe_when_probe_guard_disabled(monkeypatch):
    from app.middleware import transport as transport_module

    transport_module.settings.api_client_cidr_enforce_enabled = True
    transport_module.settings.api_client_cidr_enforce_on_probes = False
    transport_module.settings.api_allowed_cidrs = ["203.0.113.0/24"]
    transport_module.settings.transport_enforce_https = False

    request = SimpleNamespace(
        url=SimpleNamespace(path="/health", scheme="http"),
        client=SimpleNamespace(host="198.51.100.10"),
        headers={},
    )

    called = {"ok": False}

    async def _call_next(_request):
        called["ok"] = True
        return SimpleNamespace(headers={})

    await transport_module.enforce_transport_policy(request, _call_next)

    assert called["ok"] is True
