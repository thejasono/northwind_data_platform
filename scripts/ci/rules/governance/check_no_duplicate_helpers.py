#!/usr/bin/env python3
from __future__ import annotations

import ast
import sys
from pathlib import Path

RULES_ROOT = Path(__file__).resolve().parents[1]
IGNORED_FUNCTIONS = {"main"}


def _signature(node: ast.FunctionDef) -> str:
    args = [arg.arg for arg in node.args.args]
    if node.args.vararg:
        args.append(f"*{node.args.vararg.arg}")
    args.extend(arg.arg for arg in node.args.kwonlyargs)
    if node.args.kwarg:
        args.append(f"**{node.args.kwarg.arg}")
    return f"{node.name}({', '.join(args)})"


def _collect_signatures(path: Path) -> tuple[set[str], str | None]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return set(), f"{path.name}: syntax-error({exc.lineno}:{exc.offset})"
    signatures: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("test_"):
            if node.name in IGNORED_FUNCTIONS:
                continue
            signatures.add(_signature(node))
    return signatures, None


def main() -> int:
    seen: dict[str, Path] = {}
    duplicates: list[tuple[str, Path, Path]] = []
    parse_errors: list[str] = []
    for module in sorted(RULES_ROOT.glob("**/check_*.py")):
        if "_shared" in module.parts:
            continue
        signatures, parse_error = _collect_signatures(module)
        if parse_error:
            parse_errors.append(parse_error)
            continue
        for sig in signatures:
            if sig in seen:
                duplicates.append((sig, seen[sig], module))
            else:
                seen[sig] = module

    failed = False
    if parse_errors:
        failed = True
        print("unable to parse one or more rule modules:", file=sys.stderr)
        for item in parse_errors:
            print(f"  - {item}", file=sys.stderr)

    if duplicates:
        failed = True
        print("duplicate helper signatures detected:", file=sys.stderr)
        for sig, first, second in duplicates:
            print(f"  - {sig}: {first.name} and {second.name}", file=sys.stderr)

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
