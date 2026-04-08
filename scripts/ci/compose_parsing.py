from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ComposeData:
    services: dict[str, dict]
    sections: dict[str, object]


def load_text(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Missing required file: {path}")
    return path.read_text(encoding="utf-8")


def load_compose_data(path: Path) -> ComposeData:
    compose_text = load_text(path)
    raw = yaml.safe_load(compose_text)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Compose file must parse to a mapping: {path}")

    services_raw = raw.get("services") or {}
    if not isinstance(services_raw, dict):
        raise ValueError(f"Compose file `services` must be a mapping: {path}")

    services: dict[str, dict] = {}
    for name, service in services_raw.items():
        if isinstance(service, dict):
            services[str(name)] = service

    sections = {str(key): value for key, value in raw.items() if key != "services"}
    return ComposeData(services=services, sections=sections)


def get_service(compose_data: ComposeData, service_name: str) -> dict | None:
    return compose_data.services.get(service_name)


def get_environment_keys(service: dict) -> set[str]:
    environment = service.get("environment")
    if isinstance(environment, dict):
        return {str(key).strip() for key in environment if str(key).strip()}

    keys: set[str] = set()
    if not isinstance(environment, list):
        return keys

    for item in environment:
        if isinstance(item, str):
            cleaned = item.split("#", 1)[0].strip()
            if not cleaned:
                continue
            key = cleaned.split("=", 1)[0].split(":", 1)[0].strip()
            if key:
                keys.add(key)
        elif isinstance(item, dict):
            for key in item:
                key_str = str(key).strip()
                if key_str:
                    keys.add(key_str)
    return keys


def get_command_args(service: dict) -> list[str]:
    command = service.get("command")
    if command is None:
        return []

    if isinstance(command, list):
        return [str(item) for item in command]

    if isinstance(command, str):
        return shlex.split(command)

    return []


def get_labels(service: dict) -> dict[str, str]:
    labels = service.get("labels")
    parsed: dict[str, str] = {}
    if isinstance(labels, dict):
        for key, value in labels.items():
            parsed[str(key).strip()] = "" if value is None else str(value).strip()
        return parsed

    if not isinstance(labels, list):
        return parsed

    for item in labels:
        if isinstance(item, str):
            token = item.strip().strip('"\'')
            if "=" in token:
                key, value = token.split("=", 1)
            elif ":" in token:
                key, value = token.split(":", 1)
            else:
                continue
            parsed[key.strip()] = value.strip().strip('"\'')
        elif isinstance(item, dict):
            for key, value in item.items():
                parsed[str(key).strip()] = "" if value is None else str(value).strip()
    return parsed


def get_ports(service: dict) -> list[str]:
    ports = service.get("ports")
    if not isinstance(ports, list):
        return []

    parsed: list[str] = []
    for item in ports:
        if isinstance(item, str):
            parsed.append(item.strip().strip('"\''))
        elif isinstance(item, int):
            parsed.append(str(item))
        elif isinstance(item, dict):
            target = item.get("target")
            published = item.get("published")
            host_ip = item.get("host_ip")
            protocol = item.get("protocol")
            if published is not None and target is not None:
                base = f"{published}:{target}"
                if host_ip:
                    base = f"{host_ip}:{base}"
            elif target is not None:
                base = str(target)
            else:
                continue
            if protocol:
                base = f"{base}/{protocol}"
            parsed.append(base)
    return parsed
