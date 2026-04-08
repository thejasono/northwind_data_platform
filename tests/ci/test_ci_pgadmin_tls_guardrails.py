from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def _load_preflight_module():
    module_path = Path("scripts/pgadmin/pgadmin_tls_preflight.py")
    spec = importlib.util.spec_from_file_location("tests_pgadmin_tls_preflight", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_pgadmin_runtime_override_checker_flags_directory_defaults(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    cert_dir = tmp_path / "secrets" / "pgadmin"
    cert_dir.mkdir(parents=True)
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
    environment:
      PGADMIN_TLS_CERT_PATH: ./secrets/pgadmin
      PGADMIN_TLS_KEY_PATH: ./secrets/pgadmin/tls.key
  pgadmin_edge:
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_INGRESS_LISTEN_PORT $$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT' < in > out && nginx -g 'daemon off;'
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "${PGADMIN_HTTPS_HOST_PORT:-5443}"
      PGADMIN_EDGE_UPSTREAM_HOST: pgadmin_edge
      PGADMIN_EDGE_UPSTREAM_PORT: "443"
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "[env-file checks]" in stderr
    assert "default points to a directory" in stderr


def test_pgadmin_runtime_override_checker_requires_acl_renderer_command(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
    environment:
      PGADMIN_TLS_CERT_PATH: ./secrets/pgadmin/tls.crt
      PGADMIN_TLS_KEY_PATH: ./secrets/pgadmin/tls.key
  pgadmin_edge:
    command: >
      /bin/sh -c "
      set -eu
      && echo "$$PGADMIN_EDGE_ALLOWED_CIDRS" | sed 's/^ *//;s/ *$//' | awk 'NF {print "allow " $$0 ";"}'
      && nginx -g 'daemon off;'"
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
    ports:
      - 127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_INGRESS_LISTEN_PORT $$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT' < in > out && nginx -g 'daemon off;'
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "${PGADMIN_HTTPS_HOST_PORT:-5443}"
      PGADMIN_EDGE_UPSTREAM_HOST: pgadmin_edge
      PGADMIN_EDGE_UPSTREAM_PORT: "443"
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "must invoke scripts/pgadmin/render_pgadmin_acl.py" in stderr


def test_pgadmin_runtime_override_checker_rejects_container_tls_vars_as_edge_bind_source(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
    environment:
      PGADMIN_TLS_CERT_PATH: /workspace/secrets/pgadmin/tls.crt
      PGADMIN_TLS_KEY_PATH: /workspace/secrets/pgadmin/tls.key
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
    ports:
      - 127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443
    volumes:
      - ${PGADMIN_TLS_CERT_PATH:-./secrets/pgadmin/tls.crt}:/etc/nginx/tls/tls.crt:ro
      - ${PGADMIN_TLS_KEY_PATH:-./secrets/pgadmin/tls.key}:/etc/nginx/tls/tls.key:ro
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_INGRESS_LISTEN_PORT $$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT' < in > out && nginx -g 'daemon off;'
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "${PGADMIN_HTTPS_HOST_PORT:-5443}"
      PGADMIN_EDGE_UPSTREAM_HOST: pgadmin_edge
      PGADMIN_EDGE_UPSTREAM_PORT: "443"
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "must not bind tls.crt directly; mount PGADMIN_TLS_HOST_DIR instead" in stderr
    assert "must not bind tls.key directly; mount PGADMIN_TLS_HOST_DIR instead" in stderr


@pytest.mark.parametrize(
    "cert_exists,key_exists,cert_ok,key_ok,expected_ok,expected_fragment",
    [
        (False, False, False, False, False, "missing"),
        (True, True, False, False, False, "PEM parse failed"),
        (True, True, True, True, True, "TLS validated"),
    ],
)
def test_preflight_inspect_and_validate_states(
    tmp_path,
    cert_exists,
    key_exists,
    cert_ok,
    key_ok,
    expected_ok,
    expected_fragment,
):
    preflight = _load_preflight_module()
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    if cert_exists:
        cert.write_text("CERT", encoding="utf-8")
    if key_exists:
        key.write_text("KEY", encoding="utf-8")

    def fake_openssl(*args: str) -> bool:
        target = args[3]
        if target.endswith("tls.crt"):
            return cert_ok
        return key_ok

    ok, reason = preflight.inspect_tls_inputs(cert_path=cert, key_path=key, openssl_ok=fake_openssl)
    assert ok is expected_ok
    assert expected_fragment in reason


def test_preflight_rejects_directory_path(tmp_path):
    preflight = _load_preflight_module()
    cert_dir = tmp_path / "tls.crt"
    cert_dir.mkdir()
    key = tmp_path / "tls.key"
    key.write_text("KEY", encoding="utf-8")

    ok, reason = preflight.inspect_tls_inputs(cert_path=cert_dir, key_path=key, openssl_ok=lambda *_: True)
    assert ok is False
    assert "directory" in reason


def _install_fake_openssl_generate(monkeypatch, preflight, cert_path: Path, key_path: Path):
    def fake_run(args, check, stdout, stderr, text):
        assert args[:3] == ["openssl", "req", "-x509"]
        key_path.write_text("KEY", encoding="utf-8")
        cert_path.write_text("CERT", encoding="utf-8")

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)


def test_preflight_local_clean_flag_true_cleans_default_directory_and_generates(tmp_path, monkeypatch):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    key = workdir / "secrets" / "pgadmin" / "tls.key"
    cert.mkdir(parents=True)

    _install_fake_openssl_generate(monkeypatch, preflight, cert_path=cert, key_path=key)

    def fake_openssl_ok(*args: str) -> bool:
        target = Path(args[3])
        if target.suffix == ".crt":
            return target.is_file()
        return target.is_file()

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag="true",
        workdir=workdir,
        openssl_ok=fake_openssl_ok,
    )

    assert result.ok is True
    assert result.generated is True
    assert cert.is_file()
    assert key.is_file()
    assert "removed stale directory artifact:" in result.message


def test_preflight_local_clean_flag_false_directory_still_fails(tmp_path):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    cert.mkdir(parents=True)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag="false",
        workdir=workdir,
        openssl_ok=lambda *_: False,
    )

    assert result.ok is False
    assert "path points to a directory" in result.message


def test_preflight_non_local_clean_flag_true_directory_still_fails(tmp_path):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    cert.mkdir(parents=True)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="production",
        autogen_flag=None,
        clean_stale_dirs_flag="true",
        workdir=workdir,
        openssl_ok=lambda *_: False,
    )

    assert result.ok is False
    assert "path points to a directory" in result.message


@pytest.mark.parametrize("clean_flag", ["1", "true", "yes", "on", " TrUe "])
def test_preflight_local_truthy_clean_flags_cleanup_default_directory(tmp_path, monkeypatch, clean_flag):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    key = workdir / "secrets" / "pgadmin" / "tls.key"
    cert.mkdir(parents=True)

    _install_fake_openssl_generate(monkeypatch, preflight, cert_path=cert, key_path=key)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag=clean_flag,
        workdir=workdir,
        openssl_ok=lambda *_: True,
    )

    assert result.ok is True
    assert result.generated is True
    assert "removed stale directory artifact:" in result.message


@pytest.mark.parametrize("clean_flag", [None, "", "0", "false", "no", "off", " disabled "])
def test_preflight_local_falsey_clean_flags_skip_cleanup(tmp_path, clean_flag):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    cert.mkdir(parents=True)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag=clean_flag,
        workdir=workdir,
        openssl_ok=lambda *_: False,
    )

    assert result.ok is False
    assert "path points to a directory" in result.message
    assert "removed stale directory artifact:" not in result.message


def test_preflight_non_local_without_autogen_never_generates(tmp_path, monkeypatch):
    preflight = _load_preflight_module()

    def fail_if_generate(*args, **kwargs):
        raise AssertionError("openssl generation should not run for non-local context")

    monkeypatch.setattr(preflight.subprocess, "run", fail_if_generate)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="production",
        autogen_flag="false",
        clean_stale_dirs_flag="true",
        workdir=tmp_path,
        openssl_ok=lambda *_: False,
    )

    assert result.ok is False
    assert result.generated is False
    assert "Auto-generation is local-only" in result.message


def test_shell_preflight_script_is_thin_python_delegator():
    script = Path("scripts/pgadmin/pgadmin_tls_preflight.sh").read_text(encoding="utf-8")
    assert 'preflight_py="/workspace/scripts/pgadmin/pgadmin_tls_preflight.py"' in script
    assert "openssl" not in script
    assert "PGADMIN_AUTOGEN_TLS" not in script

def _run_shell_preflight(tmp_path: Path, cert_raw: str, key_raw: str) -> subprocess.CompletedProcess[str]:
    cert_path = tmp_path / "secrets" / "pgadmin" / "tls.crt"
    key_path = tmp_path / "secrets" / "pgadmin" / "tls.key"
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_text("fixture-certificate-placeholder\n", encoding="utf-8")
    key_path.write_text("fixture-private-key-placeholder\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PGADMIN_TLS_WORKDIR": str(tmp_path),
            "PGADMIN_TLS_CERT_PATH": cert_raw,
            "PGADMIN_TLS_KEY_PATH": key_raw,
        }
    )

    return subprocess.run(
        ["sh", "scripts/pgadmin/pgadmin_tls_preflight.sh"],
        cwd=Path.cwd(),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def test_shell_preflight_rejects_windows_drive_path_with_forward_slash(tmp_path):
    result = _run_shell_preflight(tmp_path, cert_raw="C:/tls/tls.crt", key_raw="./secrets/pgadmin/tls.key")
    assert result.returncode == 1
    assert "Windows drive paths are not valid inside container" in result.stderr
    assert "/workspace/C:" not in result.stderr
    assert "/C:/" not in result.stderr


def test_shell_preflight_rejects_windows_drive_path_with_backslash(tmp_path):
    result = _run_shell_preflight(tmp_path, cert_raw=r"C:\tls\tls.crt", key_raw="./secrets/pgadmin/tls.key")
    assert result.returncode == 1
    assert "Windows drive paths are not valid inside container" in result.stderr
    assert "/workspace/C:" not in result.stderr
    assert "/C:\\" not in result.stderr


def test_shell_preflight_accepts_git_bash_style_drive_path_as_absolute(tmp_path):
    result = _run_shell_preflight(tmp_path, cert_raw="/c/tls/tls.crt", key_raw="./secrets/pgadmin/tls.key")
    assert result.returncode == 0
    assert "Resolved TLS paths: cert_path=/c/tls/tls.crt" in result.stdout
    assert "key_path=" in result.stdout
    assert "/workspace//c/tls/tls.crt" not in result.stdout


def test_preflight_local_clean_flag_true_non_default_directory_fails_without_deletion(tmp_path):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "custom" / "tls.crt"
    cert.mkdir(parents=True)

    result = preflight.run_preflight(
        cert_path_raw="./custom/tls.crt",
        key_path_raw="./custom/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag="true",
        workdir=workdir,
        openssl_ok=lambda *_: False,
    )

    assert cert.is_dir()
    assert result.ok is False
    assert "path points to a directory" in result.message
    assert "removed stale directory artifact:" not in result.message


def test_preflight_generated_artifacts_must_revalidate(tmp_path, monkeypatch):
    preflight = _load_preflight_module()
    workdir = tmp_path
    cert = workdir / "secrets" / "pgadmin" / "tls.crt"
    key = workdir / "secrets" / "pgadmin" / "tls.key"

    _install_fake_openssl_generate(monkeypatch, preflight, cert_path=cert, key_path=key)

    result = preflight.run_preflight(
        cert_path_raw="./secrets/pgadmin/tls.crt",
        key_path_raw="./secrets/pgadmin/tls.key",
        env="local",
        autogen_flag=None,
        clean_stale_dirs_flag="false",
        workdir=workdir,
        openssl_ok=lambda *_: False,
    )

    assert result.ok is False
    assert "auto-generated TLS artifacts did not pass validation" in result.message


def _load_acl_render_module():
    module_path = Path("scripts/pgadmin/render_pgadmin_acl.py")
    spec = importlib.util.spec_from_file_location("tests_pgadmin_acl_render", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_pgadmin_acl_single_cidr_input():
    acl = _load_acl_render_module()
    cidrs = acl.parse_allowed_cidrs("10.0.0.0/8")
    assert cidrs == ["10.0.0.0/8"]
    assert acl.render_acl(cidrs) == "allow 10.0.0.0/8;\ndeny all;\n"


def test_pgadmin_acl_multiple_cidrs_input_trims_and_skips_empty():
    acl = _load_acl_render_module()
    cidrs = acl.parse_allowed_cidrs(" 10.0.0.0/8, ,172.20.0.0/16 ,10.4.7.9/32 ")
    assert cidrs == ["10.0.0.0/8", "172.20.0.0/16", "10.4.7.9/32"]


def test_pgadmin_acl_rejects_invalid_cidr():
    acl = _load_acl_render_module()
    with pytest.raises(ValueError, match="invalid CIDR"):
        acl.parse_allowed_cidrs("10.0.0.0/8,not-a-cidr")


def test_pgadmin_acl_uses_legacy_fallback_when_cidrs_unset():
    acl = _load_acl_render_module()
    resolved = acl.resolve_allowed_cidrs(
        cidrs_raw="   ",
        legacy_cidr_raw="10.4.7.9/32",
        default_cidrs=acl.DEFAULT_ALLOWED_CIDRS,
    )
    assert resolved == "10.4.7.9/32"


def test_pgadmin_acl_prefers_edge_cidrs_over_legacy_vars():
    acl = _load_acl_render_module()
    resolved = acl.resolve_allowed_cidrs(
        cidrs_raw="192.168.20.0/24",
        legacy_cidr_raw="10.4.7.9/32",
        default_cidrs=acl.DEFAULT_ALLOWED_CIDRS,
    )
    assert resolved == "192.168.20.0/24"


def test_pgadmin_runtime_override_checker_requires_ingress_adapter_service(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert ("missing pgadmin_ingress_adapter service" in stderr) or ("pgAdmin shared ingress services must be defined together when enabled" in stderr)


def test_pgadmin_runtime_override_checker_rejects_published_ports_on_pgadmin_edge(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
  pgadmin_ingress_adapter:
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "pgadmin_edge must not publish host ports" in stderr


def test_pgadmin_runtime_override_checker_requires_real_ip_directives(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
  pgadmin_ingress_adapter:
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
""",
        encoding="utf-8",
    )
    edge_template = tmp_path / "docker" / "nginx" / "pgadmin_edge.conf.template"
    edge_template.parent.mkdir(parents=True)
    edge_template.write_text(
        """server {
    listen 443 ssl;
    location / {
        include /etc/nginx/conf.d/pgadmin_edge_acl.conf;
    }
}
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "NGINX_EDGE_TEMPLATE_FILE", edge_template)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "[nginx template checks]" in stderr
    assert "missing `real_ip_header X-Forwarded-For;`" in stderr
    assert "missing `set_real_ip_from`" in stderr


def test_pgadmin_runtime_override_checker_rejects_log_format_in_edge_server_context(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    edge_template = tmp_path / "pgadmin_edge.conf.template"
    ingress_template = tmp_path / "pgadmin_ingress_adapter.conf.template"

    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < in > out && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "443"
      PGADMIN_EDGE_UPSTREAM_HOST: pgadmin_edge
      PGADMIN_EDGE_UPSTREAM_PORT: "443"
  pgadmin_edge_preserve_ip:
    profiles: ["shared-preserve-ip"]
    environment:
      PGADMIN_EDGE_REQUIRE_TRUSTED_PROXY_CIDRS: "true"
    ports:
      - 127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443
  pgadmin_ingress_adapter_preserve_ip:
    profiles: ["shared-preserve-ip"]
    network_mode: host
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: ${PGADMIN_HTTPS_HOST_PORT:-5443}
      PGADMIN_EDGE_UPSTREAM_HOST: 127.0.0.1
      PGADMIN_EDGE_UPSTREAM_PORT: ${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}
""",
        encoding="utf-8",
    )
    edge_template.write_text(
        """
server {
    listen 443 ssl;
    real_ip_header X-Forwarded-For;
    set_real_ip_from 127.0.0.1;
    include /etc/nginx/conf.d/pgadmin_edge_acl.conf;
    real_ip_recursive on;
    log_format pgadmin_edge '$remote_addr';
}
""",
        encoding="utf-8",
    )
    ingress_template.write_text(
        """
server {
    listen ${PGADMIN_INGRESS_LISTEN_PORT} ssl;
    location / {
      proxy_pass https://${PGADMIN_EDGE_UPSTREAM_HOST}:${PGADMIN_EDGE_UPSTREAM_PORT};
    }
}
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "NGINX_EDGE_TEMPLATE_FILE", edge_template)
    monkeypatch.setattr(checker, "NGINX_INGRESS_TEMPLATE_FILE", ingress_template)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "`log_format` is invalid in server context" in stderr


def test_pgadmin_runtime_override_checker_rejects_ingress_template_default_interpolation(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    edge_template = tmp_path / "pgadmin_edge.conf.template"
    ingress_template = tmp_path / "pgadmin_ingress_adapter.conf.template"

    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < in > out && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "443"
      PGADMIN_EDGE_UPSTREAM_HOST: pgadmin_edge
      PGADMIN_EDGE_UPSTREAM_PORT: "443"
  pgadmin_edge_preserve_ip:
    profiles: ["shared-preserve-ip"]
    environment:
      PGADMIN_EDGE_REQUIRE_TRUSTED_PROXY_CIDRS: "true"
    ports:
      - 127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443
  pgadmin_ingress_adapter_preserve_ip:
    profiles: ["shared-preserve-ip"]
    network_mode: host
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: ${PGADMIN_HTTPS_HOST_PORT:-5443}
      PGADMIN_EDGE_UPSTREAM_HOST: 127.0.0.1
      PGADMIN_EDGE_UPSTREAM_PORT: ${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}
""",
        encoding="utf-8",
    )
    edge_template.write_text(
        """
server {
    listen 443 ssl;
    real_ip_header X-Forwarded-For;
    set_real_ip_from 127.0.0.1;
    include /etc/nginx/conf.d/pgadmin_edge_acl.conf;
    real_ip_recursive on;
}
""",
        encoding="utf-8",
    )
    ingress_template.write_text(
        """
server {
    listen ${PGADMIN_INGRESS_LISTEN_PORT:-443} ssl;
    location / {
      proxy_pass https://${PGADMIN_EDGE_UPSTREAM_HOST:-pgadmin_edge}:${PGADMIN_EDGE_UPSTREAM_PORT:-443};
    }
}
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "NGINX_EDGE_TEMPLATE_FILE", edge_template)
    monkeypatch.setattr(checker, "NGINX_INGRESS_TEMPLATE_FILE", ingress_template)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "template must not use shell default interpolation" in stderr


def test_pgadmin_runtime_override_checker_requires_ingress_env_vars(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    edge_template = tmp_path / "pgadmin_edge.conf.template"
    ingress_template = tmp_path / "pgadmin_ingress_adapter.conf.template"

    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < in > out && nginx -g 'daemon off;'
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
      PGADMIN_EDGE_TRUSTED_PROXY_CIDRS: 172.16.0.0/12
  pgadmin_ingress_adapter:
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: "443"
  pgadmin_edge_preserve_ip:
    profiles: ["shared-preserve-ip"]
    environment:
      PGADMIN_EDGE_REQUIRE_TRUSTED_PROXY_CIDRS: "true"
    ports:
      - 127.0.0.1:${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}:443
  pgadmin_ingress_adapter_preserve_ip:
    profiles: ["shared-preserve-ip"]
    network_mode: host
    command: envsubst '$$PGADMIN_EDGE_UPSTREAM_HOST $$PGADMIN_EDGE_UPSTREAM_PORT $$PGADMIN_INGRESS_LISTEN_PORT' < in > out
    environment:
      PGADMIN_INGRESS_LISTEN_PORT: ${PGADMIN_HTTPS_HOST_PORT:-5443}
      PGADMIN_EDGE_UPSTREAM_PORT: ${PGADMIN_EDGE_INTERNAL_HOST_PORT:-15443}
""",
        encoding="utf-8",
    )
    edge_template.write_text(
        """
server {
    listen 443 ssl;
    real_ip_header X-Forwarded-For;
    set_real_ip_from 127.0.0.1;
    include /etc/nginx/conf.d/pgadmin_edge_acl.conf;
    real_ip_recursive on;
}
""",
        encoding="utf-8",
    )
    ingress_template.write_text(
        """
server {
    listen ${PGADMIN_INGRESS_LISTEN_PORT} ssl;
    location / {
      proxy_pass https://${PGADMIN_EDGE_UPSTREAM_HOST}:${PGADMIN_EDGE_UPSTREAM_PORT};
    }
}
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [compose])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.setattr(checker, "NGINX_EDGE_TEMPLATE_FILE", edge_template)
    monkeypatch.setattr(checker, "NGINX_INGRESS_TEMPLATE_FILE", ingress_template)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "[compose topology checks]" in stderr
    assert "pgadmin_ingress_adapter must define `PGADMIN_EDGE_UPSTREAM_HOST`" in stderr
    assert "pgadmin_ingress_adapter_preserve_ip must define `PGADMIN_EDGE_UPSTREAM_HOST`" in stderr


def test_pgadmin_runtime_override_checker_deduplicates_env_file_paths(tmp_path, monkeypatch):
    checker = load_ci_checker("check_pgadmin_runtime_overrides.py")
    compose = tmp_path / "docker-compose.tools.yaml"
    compose.write_text(
        """
services:
  pgadmin_proxy:
    command: /entrypoint.d/pgadmin_tls_preflight.sh && envsubst '$$PGADMIN_TLS_CERT_PATH $$PGADMIN_TLS_KEY_PATH' < a > b && nginx -g 'daemon off;'
    environment:
      PGADMIN_TLS_CERT_PATH: ./secrets/pgadmin/tls.crt
      PGADMIN_TLS_KEY_PATH: ./secrets/pgadmin/tls.key
  pgadmin_edge:
    command: python3 /workspace/scripts/pgadmin/render_pgadmin_acl.py --output /etc/nginx/conf.d/pgadmin_edge_acl.conf && nginx -g 'daemon off;'
    environment:
      PGADMIN_EDGE_ALLOWED_CIDRS: 192.168.20.0/24
    ports:
      - ${PGADMIN_HTTPS_HOST_PORT:-5443}:443
""",
        encoding="utf-8",
    )
    bad_env = tmp_path / ".env"
    bad_env.write_text("PGADMIN_CONFIG_PREFERRED_URL_SCHEME=https\n", encoding="utf-8")

    monkeypatch.setattr(checker, "FILES_TO_CHECK", [bad_env, bad_env])
    monkeypatch.setattr(checker, "COMPOSE_FILE", compose)
    monkeypatch.chdir(tmp_path)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert stderr.count("PGADMIN_CONFIG_PREFERRED_URL_SCHEME") == 1
