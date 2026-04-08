from __future__ import annotations

import os
import subprocess
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts/network/verify_api_ingress_policy.sh"


IP_SCRIPT = """#!/usr/bin/env bash
if [[ \"$1\" == \"-4\" && \"$2\" == \"-o\" && \"$3\" == \"addr\" && \"$4\" == \"show\" && \"$5\" == \"scope\" && \"$6\" == \"global\" ]]; then
cat <<'OUT'
2: eth0    inet 10.230.56.21/24 brd 10.230.56.255 scope global eth0
3: eth1    inet 10.230.57.21/24 brd 10.230.57.255 scope global eth1
OUT
exit 0
fi
printf 'unexpected ip invocation: %s\n' \"$*\" >&2
exit 1
"""


SINGLE_IP_SCRIPT = """#!/usr/bin/env bash
if [[ \"$1\" == \"-4\" && \"$2\" == \"-o\" && \"$3\" == \"addr\" && \"$4\" == \"show\" && \"$5\" == \"scope\" && \"$6\" == \"global\" ]]; then
cat <<'OUT'
2: eth0    inet 10.230.56.21/24 brd 10.230.56.255 scope global eth0
OUT
exit 0
fi
printf 'unexpected ip invocation: %s\n' \"$*\" >&2
exit 1
"""


def _make_fake_bin(tmp_path: Path, curl_body: str, *, ip_body: str = IP_SCRIPT) -> Path:
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()

    (fake_bin / "ss").write_text(
        "#!/usr/bin/env bash\n"
        "echo 'State Recv-Q Send-Q Local Address:Port Peer Address:Port'\n"
        "echo 'LISTEN 0 128 0.0.0.0:8000 0.0.0.0:*'\n"
    )
    (fake_bin / "ip").write_text(ip_body)
    (fake_bin / "curl").write_text(curl_body)
    os.chmod(fake_bin / "ss", 0o755)
    os.chmod(fake_bin / "ip", 0o755)
    os.chmod(fake_bin / "curl", 0o755)
    return fake_bin


def _run(args: list[str], fake_bin: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _curl_script() -> str:
    return (
        "#!/usr/bin/env bash\n"
        "args=(\"$@\")\n"
        "interface=\"\"\n"
        "url=\"${args[-1]}\"\n"
        "for ((i=0; i<${#args[@]}; i++)); do\n"
        "  if [[ \"${args[$i]}\" == \"--interface\" ]]; then interface=\"${args[$((i+1))]}\"; fi\n"
        "done\n"
        "if [[ \"$url\" == *\"/api/v1/protected/ping\" ]]; then\n"
        "  if [[ \"$interface\" == \"10.230.56.21\" ]]; then printf '200'; exit 0; fi\n"
        "  if [[ \"$interface\" == \"10.230.57.21\" ]]; then printf '403'; exit 0; fi\n"
        "fi\n"
        "if [[ \"$interface\" == \"10.230.56.21\" ]]; then printf '302'; exit 0; fi\n"
        "if [[ \"$interface\" == \"10.230.57.21\" ]]; then printf '403'; exit 0; fi\n"
        "printf '500'\n"
    )


def test_host_protected_path_and_api_key_resolve_from_env(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        [],
        fake_bin,
        {
            "API_LAN_HOST": "10.230.56.12",
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_PROTECTED_PATH": "/api/v1/protected/ping",
            "API_INGRESS_TEST_KEY": "env-test-key",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Target host: 10.230.56.12:8000 [env(API_LAN_HOST)]" in result.stdout
    assert "Protected path: /api/v1/protected/ping [env(API_PROTECTED_PATH)]" in result.stdout
    assert "API key source: env(API_INGRESS_TEST_KEY)" in result.stdout
    assert "RESULT: PASS" in result.stdout


def test_explicit_env_source_overrides_are_used_and_reported(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_ALLOWED_SOURCE": "10.230.56.21",
            "API_DISALLOWED_SOURCE": "10.230.57.21",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Allowed source binding: 10.230.56.21 [env(API_ALLOWED_SOURCE)]" in result.stdout
    assert "Disallowed source binding: 10.230.57.21 [env(API_DISALLOWED_SOURCE)]" in result.stdout


def test_automatic_source_selection_from_local_interfaces_and_cidrs(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {"API_ALLOWED_CIDRS": "10.230.56.0/24"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "Allowed source binding: 10.230.56.21 [auto-detected from local interfaces via API_ALLOWED_CIDRS]"
        in result.stdout
    )
    assert (
        "Disallowed source binding: 10.230.57.21 [auto-detected from local interfaces outside API_ALLOWED_CIDRS]"
        in result.stdout
    )


def test_automatic_single_source_fallback_when_policy_allows_it(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script(), ip_body=SINGLE_IP_SCRIPT)

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_REQUIRE_DISALLOWED_SOURCE": "false",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "Disallowed source binding: <skipped> [fallback(single-source permitted by API_REQUIRE_DISALLOWED_SOURCE=false)]"
        in result.stdout
    )
    assert "RESULT: PASS" in result.stdout


def test_hard_failure_when_two_source_mode_required_and_no_disallowed_local_ip_exists(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script(), ip_body=SINGLE_IP_SCRIPT)

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {"API_ALLOWED_CIDRS": "10.230.56.0/24", "API_REQUIRE_DISALLOWED_SOURCE": "true"},
    )

    assert result.returncode == 2
    assert "could not auto-select disallowed source" in result.stderr
    assert "Set API_REQUIRE_DISALLOWED_SOURCE=false to allow automatic single-source fallback" in result.stderr


def test_cli_single_source_still_forces_allowed_only_verification(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12", "--single-source"],
        fake_bin,
        {"API_ALLOWED_CIDRS": "10.230.56.0/24"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Disallowed source binding: <skipped> [forced by CLI(--single-source)]" in result.stdout


def test_cli_overrides_env_for_host_and_sources(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        [
            "--host",
            "10.230.56.99",
            "--allowed-source",
            "10.230.56.21",
            "--disallowed-source",
            "10.230.57.21",
        ],
        fake_bin,
        {
            "API_LAN_HOST": "10.230.56.12",
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_ALLOWED_SOURCE": "10.230.56.55",
            "API_DISALLOWED_SOURCE": "10.230.57.55",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Target host: 10.230.56.99:8000 [CLI]" in result.stdout
    assert "Allowed source binding: 10.230.56.21 [CLI]" in result.stdout
    assert "Disallowed source binding: 10.230.57.21 [CLI]" in result.stdout


def test_validation_fails_for_non_local_explicit_env_sources(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_ALLOWED_SOURCE": "10.230.56.99",
            "API_DISALLOWED_SOURCE": "10.230.57.21",
        },
    )

    assert result.returncode == 2
    assert "allowed source 10.230.56.99 is not assigned to a local interface" in result.stderr


def test_validation_fails_for_allowed_source_outside_allowed_cidrs(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_ALLOWED_SOURCE": "10.230.57.21",
            "API_DISALLOWED_SOURCE": "10.230.56.21",
        },
    )

    assert result.returncode == 2
    assert "allowed source 10.230.57.21 must be inside API_ALLOWED_CIDRS=10.230.56.0/24" in result.stderr


def test_validation_fails_for_disallowed_source_inside_allowed_cidrs(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        ["--host", "10.230.56.12"],
        fake_bin,
        {
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_ALLOWED_SOURCE": "10.230.56.21",
            "API_DISALLOWED_SOURCE": "10.230.56.21",
        },
    )

    assert result.returncode == 2
    assert "disallowed source 10.230.56.21 must be outside API_ALLOWED_CIDRS=10.230.56.0/24" in result.stderr


def test_api_key_env_falls_back_to_api_key_when_dedicated_key_is_unset(tmp_path: Path) -> None:
    fake_bin = _make_fake_bin(tmp_path, _curl_script())

    result = _run(
        [],
        fake_bin,
        {
            "API_LAN_HOST": "10.230.56.12",
            "API_ALLOWED_CIDRS": "10.230.56.0/24",
            "API_PROTECTED_PATH": "/api/v1/protected/ping",
            "API_KEY": "shared-key",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "API key source: env(API_KEY)" in result.stdout
