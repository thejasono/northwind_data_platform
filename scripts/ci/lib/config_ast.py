from __future__ import annotations

import ast


def extract_settings_env_catalog(config_src: str) -> set[str]:
    tree = ast.parse(config_src)
    env_names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "Field":
            continue
        for keyword in node.keywords:
            if keyword.arg != "env":
                continue
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                env_names.add(keyword.value.value)
                continue
            if isinstance(keyword.value, (ast.Tuple, ast.List)):
                for item in keyword.value.elts:
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        env_names.add(item.value)
    return env_names


def stringify_message(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = stringify_message(node.left)
        right = stringify_message(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
                continue
            if isinstance(value, ast.FormattedValue):
                rendered = ast.unparse(value.value) if hasattr(ast, "unparse") else ""
                parts.append(f"{{{rendered}}}" if rendered else "{}")
        return "".join(parts)
    return None
