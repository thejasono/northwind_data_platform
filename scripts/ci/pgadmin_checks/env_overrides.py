from __future__ import annotations

import re
from pathlib import Path


def _strip_inline_comment(line: str) -> str:
    hash_pos = line.find("#")
    return line if hash_pos == -1 else line[:hash_pos]


def _is_quoted_python_string(value: str) -> bool:
    value = value.strip()
    return bool(re.fullmatch(r"(['\"]).*\1", value)) and len(value) >= 2


def _extract_interpolation_default(raw: str) -> str | None:
    match = re.fullmatch(r"\$\{[A-Za-z0-9_]+:-([^}]+)\}", raw.strip())
    if not match:
        return None
    return match.group(1).strip()


def _looks_like_known_directory(path_value: str) -> bool:
    candidate = Path(path_value)
    return candidate.is_dir()


def check_env_override_files(
    files_to_check: list[Path],
    preferred_url_scheme_key: str,
    timeout_keys: set[str],
    tls_path_keys: set[str],
) -> list[str]:
    failures: list[str] = []

    for file in files_to_check:
        if not file.exists():
            continue

        for number, raw_line in enumerate(file.read_text().splitlines(), start=1):
            line = _strip_inline_comment(raw_line).strip()
            if not line:
                continue

            if ":" in line and not line.startswith("export "):
                key, value = line.split(":", 1)
            elif "=" in line:
                key, value = line.split("=", 1)
                key = key.removeprefix("export ").strip()
            else:
                continue

            key = key.strip()
            value = value.strip().strip('"').strip("'")

            if key == preferred_url_scheme_key:
                if not _is_quoted_python_string(value):
                    failures.append(
                        f"{file}:{number} {preferred_url_scheme_key} must be Python-string quoted (example: \"'https'\")"
                    )

            if key in timeout_keys:
                if value in {"", "''", '""'}:
                    failures.append(f"{file}:{number} {key} must not be empty")

            if key in tls_path_keys:
                default_value = _extract_interpolation_default(value) or value
                if _looks_like_known_directory(default_value):
                    failures.append(
                        f"{file}:{number} {key} default points to a directory ({default_value}); must point to a TLS file"
                    )

    return failures
