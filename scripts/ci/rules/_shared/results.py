from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RuleFailureBucket:
    failures: dict[str, list[str]] = field(default_factory=dict)

    def add(self, section: str, message: str) -> None:
        self.failures.setdefault(section, []).append(message)

    def has_failures(self) -> bool:
        return any(self.failures.values())

    def render(self) -> str:
        blocks: list[str] = []
        for section in sorted(self.failures):
            lines = self.failures[section]
            if not lines:
                continue
            bullet_lines = "\n".join(f"- {line}" for line in lines)
            blocks.append(f"[{section}]\n{bullet_lines}")
        return "\n\n".join(blocks)
