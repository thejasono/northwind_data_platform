#!/usr/bin/env python3
"""Validate/fix pgAdmin TLS input paths for shared-mode proxy startup."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class PreflightResult:
    ok: bool
    generated: bool
    message: str
    cert_path: Path
    key_path: Path


def _is_true(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def is_local_context(env: str | None, autogen_flag: str | None) -> bool:
    return (env or "").strip().lower() == "local" or _is_true(autogen_flag)


def _is_windows_drive_path(path_value: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/].*", path_value))


def resolve_path(path_value: str, workdir: Path, label: str) -> Path:
    if _is_windows_drive_path(path_value):
        raise ValueError(
            f"{label} path uses Windows drive notation ({path_value}); Windows drive paths are not valid inside container. "
            "Use /workspace/... and matching host bind vars (PGADMIN_TLS_CERT_HOST_PATH/PGADMIN_TLS_KEY_HOST_PATH)."
        )
    raw = Path(path_value)
    return raw if raw.is_absolute() else workdir / raw


def _is_within_workspace(path: Path, workspace_root: Path) -> bool:
    try:
        path.resolve().relative_to(workspace_root.resolve())
    except ValueError:
        return False
    return True


def _is_external_absolute_path(path: Path, workspace_root: Path) -> bool:
    return path.is_absolute() and not _is_within_workspace(path, workspace_root)


def _openssl_ok(*args: str) -> bool:
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return proc.returncode == 0


def inspect_tls_inputs(
    cert_path: Path,
    key_path: Path,
    openssl_ok: Callable[..., bool] = _openssl_ok,
) -> tuple[bool, str]:
    for label, path in (("certificate", cert_path), ("private key", key_path)):
        if path.is_dir():
            return False, f"{label} path points to a directory: {path}"

    if not cert_path.exists() or not key_path.exists():
        return False, "TLS cert/key file is missing"

    cert_ok = openssl_ok("openssl", "x509", "-in", str(cert_path), "-noout")
    key_ok = openssl_ok("openssl", "pkey", "-in", str(key_path), "-noout")
    if cert_ok and key_ok:
        return True, "TLS validated"

    return False, "TLS cert/key file exists but PEM parse failed"


def run_preflight(
    cert_path_raw: str,
    key_path_raw: str,
    env: str | None,
    autogen_flag: str | None,
    clean_stale_dirs_flag: str | None,
    workdir: Path,
    openssl_ok: Callable[..., bool] = _openssl_ok,
) -> PreflightResult:
    try:
        cert_path = resolve_path(cert_path_raw, workdir, "certificate")
        key_path = resolve_path(key_path_raw, workdir, "private key")
    except ValueError as exc:
        return PreflightResult(ok=False, generated=False, message=str(exc), cert_path=Path(cert_path_raw), key_path=Path(key_path_raw))

    local = is_local_context(env=env, autogen_flag=autogen_flag)
    clean_stale_dirs = _is_true(clean_stale_dirs_flag)
    cleanup_messages: list[str] = []

    default_cert_path = workdir / "secrets" / "pgadmin" / "tls.crt"
    default_key_path = workdir / "secrets" / "pgadmin" / "tls.key"
    should_attempt_cleanup = local and clean_stale_dirs

    tls_dir = workdir / "secrets" / "pgadmin"
    if local:
        tls_dir.mkdir(parents=True, exist_ok=True)

    for path, default_path in ((cert_path, default_cert_path), (key_path, default_key_path)):
        if not should_attempt_cleanup or not path.is_dir():
            continue
        if not _is_within_workspace(path, workdir):
            continue
        if path.resolve() != default_path.resolve():
            continue
        if path.name not in {"tls.crt", "tls.key"}:
            continue
        try:
            shutil.rmtree(path)
        except OSError:
            continue
        cleanup_messages.append(f"removed stale directory artifact: {path}")

    resolved_message = f"Resolved TLS paths: cert_path={cert_path} key_path={key_path}"
    if local and (
        _is_external_absolute_path(cert_path, workdir)
        or _is_external_absolute_path(key_path, workdir)
    ):
        return PreflightResult(
            ok=True,
            generated=False,
            message="\n".join(
                [
                    resolved_message,
                    "TLS validation skipped for external absolute path(s) in local mode.",
                ]
            ),
            cert_path=cert_path,
            key_path=key_path,
        )

    valid, reason = inspect_tls_inputs(cert_path=cert_path, key_path=key_path, openssl_ok=openssl_ok)
    if valid:
        message = "\n".join([resolved_message, *cleanup_messages, f"TLS validated ({cert_path}, {key_path})"])
        return PreflightResult(ok=True, generated=False, message=message, cert_path=cert_path, key_path=key_path)

    if local and "directory" in reason:
        return PreflightResult(
            ok=False,
            generated=False,
            message=(
                f"{resolved_message}\n"
                "pgAdmin TLS preflight failed: "
                f"{reason}. Remove directory artifacts named tls.crt/tls.key and rerun TLS bootstrap."
            ),
            cert_path=cert_path,
            key_path=key_path,
        )

    if local:
        cert_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                os.environ.get("PGADMIN_TLS_AUTOGEN_DAYS", "365"),
                "-subj",
                "/CN=localhost",
                "-keyout",
                str(key_path),
                "-out",
                str(cert_path),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        generated_valid, generated_reason = inspect_tls_inputs(
            cert_path=cert_path,
            key_path=key_path,
            openssl_ok=openssl_ok,
        )
        if not generated_valid:
            return PreflightResult(
                ok=False,
                generated=True,
                message=(
                    f"{resolved_message}\n"
                    "pgAdmin TLS preflight failed: auto-generated TLS artifacts did not pass validation: "
                    f"{generated_reason}."
                ),
                cert_path=cert_path,
                key_path=key_path,
            )

        return PreflightResult(
            ok=True,
            generated=True,
            message="\n".join(
                [
                    resolved_message,
                    *cleanup_messages,
                    f"self-signed cert generated (local only) ({cert_path}, {key_path})",
                ]
            ),
            cert_path=cert_path,
            key_path=key_path,
        )

    remediation = (
        f"{resolved_message}\n"
        "pgAdmin TLS preflight failed: "
        f"{reason}. Set PGADMIN_TLS_CERT_PATH/PGADMIN_TLS_KEY_PATH to valid PEM files. "
        "Do not point either variable at a directory. Auto-generation is local-only "
        "(ENV=local or PGADMIN_AUTOGEN_TLS=true)."
    )
    return PreflightResult(ok=False, generated=False, message=remediation, cert_path=cert_path, key_path=key_path)


def _write_env_exports(env_out: Path, cert_path: Path, key_path: Path) -> None:
    env_out.write_text(
        "\n".join(
            [
                f"export PGADMIN_TLS_CERT_PATH={shlex.quote(str(cert_path))}",
                f"export PGADMIN_TLS_KEY_PATH={shlex.quote(str(key_path))}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", default=os.environ.get("PGADMIN_TLS_WORKDIR", "/workspace"))
    parser.add_argument("--env-out", default=None)
    args = parser.parse_args()

    cert = os.environ.get("PGADMIN_TLS_CERT_PATH", "./secrets/pgadmin/tls.crt")
    key = os.environ.get("PGADMIN_TLS_KEY_PATH", "./secrets/pgadmin/tls.key")

    result = run_preflight(
        cert_path_raw=cert,
        key_path_raw=key,
        env=os.environ.get("ENV"),
        autogen_flag=os.environ.get("PGADMIN_AUTOGEN_TLS"),
        clean_stale_dirs_flag=os.environ.get("PGADMIN_TLS_CLEAN_STALE_DIRS"),
        workdir=Path(args.workdir),
    )
    prefix = "[pgadmin-tls-preflight]"
    stream = sys.stdout if result.ok else sys.stderr
    print(f"{prefix} {result.message}", file=stream)

    if result.ok and args.env_out:
        _write_env_exports(Path(args.env_out), result.cert_path, result.key_path)

    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
