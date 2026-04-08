from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = (ROOT / "app", ROOT / "tests", ROOT / "scripts")

DEPRECATED = {
    "app.database": "app.db",
    "app.compat": "app.db",
    "app.compat.database": "app.db",
    "app.schemas": "app.routes.schemas.*",
    "app.rate_limit": "app.middleware.rate_limit.factory",
    "app.api": "app.runtime.main (ASGI app) or app.routes.* (routers/schemas)",
    "app.dependencies": "app.core.dependencies",
    "app.core.deps": "app.core.dependencies",
}

FROM_APP_ALIASES = {
    "database": "app.db",
    "compat": "app.db",
    "schemas": "app.routes.schemas.*",
    "rate_limit": "app.middleware.rate_limit.factory",
    "api": "app.runtime.main (ASGI app) or app.routes.* (routers/schemas)",
    "dependencies": "app.core.dependencies",
}


def iter_py_files() -> list[Path]:
    files: list[Path] = []
    for scan_dir in SCAN_DIRS:
        if not scan_dir.exists():
            continue
        for path in scan_dir.rglob("*.py"):
            files.append(path)
    return sorted(files)


def find_deprecated_imports(path: Path) -> list[tuple[int, str, str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    hits: list[tuple[int, str, str]] = []
    seen: set[tuple[int, str, str]] = set()

    def add_hit(lineno: int, module_name: str, canonical: str) -> None:
        hit = (lineno, module_name, canonical)
        if hit in seen:
            return
        seen.add(hit)
        hits.append(hit)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                for deprecated, canonical in DEPRECATED.items():
                    if name == deprecated or name.startswith(f"{deprecated}."):
                        add_hit(node.lineno, name, canonical)
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            module = node.module

            if module == "app":
                for alias in node.names:
                    canonical = FROM_APP_ALIASES.get(alias.name)
                    if canonical:
                        add_hit(node.lineno, f"app.{alias.name}", canonical)

            # Explicitly ban legacy relative imports like `from ..api import ...`.
            if node.level >= 2 and (
                module == "api" or module.startswith("api.")
            ):
                add_hit(node.lineno, f"{'.' * node.level}{module}", "app.routes")

            for deprecated, canonical in DEPRECATED.items():
                if module == deprecated or module.startswith(f"{deprecated}."):
                    add_hit(node.lineno, module, canonical)

    return hits


def main() -> int:
    violations: list[str] = []
    for path in iter_py_files():
        for line, module, canonical in find_deprecated_imports(path):
            rel = path.relative_to(ROOT)
            violations.append(
                f"{rel}:{line}: deprecated import '{module}' (use '{canonical}')"
            )

    if violations:
        print("Deprecated import check failed:")
        for violation in violations:
            print(violation)
        return 1

    print("Deprecated import check passed: zero deprecated imports found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
