from __future__ import annotations


def format_section(title: str, lines: list[str]) -> str:
    body = "\n".join(f"- {line}" for line in lines)
    return f"[{title}]\n{body}" if body else f"[{title}]"


def format_violation(scope: str, detail: str) -> str:
    return f"{scope}: {detail}"
