from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from scripts.ci import compose_parsing


@dataclass(frozen=True)
class ComposeAccessor:
    data: compose_parsing.ComposeData

    def get_service(self, service_name: str) -> dict | None:
        return compose_parsing.get_service(self.data, service_name)


def load_compose(path: str | Path = "docker-compose.yml") -> ComposeAccessor:
    compose_data = compose_parsing.load_compose_data(Path(path))
    return ComposeAccessor(data=compose_data)
