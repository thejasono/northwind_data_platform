from __future__ import annotations

from scripts.ci.compose_parsing import (
    get_command_args,
    get_environment_keys,
    get_labels,
    get_ports,
    get_service,
    load_compose_data,
    load_text,
)


def test_load_text_raises_for_missing_file(tmp_path):
    missing = tmp_path / "missing.yaml"

    try:
        load_text(missing)
    except FileNotFoundError as exc:
        assert str(exc) == f"Missing required file: {missing}"
    else:
        raise AssertionError("expected FileNotFoundError")


def test_structured_compose_helpers_read_service_fields(tmp_path):
    compose_file = tmp_path / "compose.yaml"
    compose_file.write_text(
        """
services:
  api:
    environment:
      KEY_ONE: "one"
      KEY_TWO: "two"
    labels:
      owner: platform
    ports:
      - "127.0.0.1:8080:80"
    command: /bin/sh -c "echo ready"
""",
        encoding="utf-8",
    )

    compose_data = load_compose_data(compose_file)
    service = get_service(compose_data, "api")

    assert service is not None
    assert get_environment_keys(service) == {"KEY_ONE", "KEY_TWO"}
    assert get_labels(service) == {"owner": "platform"}
    assert get_ports(service) == ["127.0.0.1:8080:80"]
    assert get_command_args(service) == ["/bin/sh", "-c", "echo ready"]


def test_get_service_returns_none_for_missing_service(tmp_path):
    compose_file = tmp_path / "compose.yaml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    compose_data = load_compose_data(compose_file)
    assert get_service(compose_data, "migrate") is None
