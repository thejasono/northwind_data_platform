from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_checker_passes_when_render_command_and_all_vars_declared(tmp_path, monkeypatch):
    checker = load_ci_checker("check_alertmanager_runtime_config.py")

    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        '''
services:
  alertmanager:
    command:
      - >-
        sed
        -e "s|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|g"
        -e "s|$${ALERTMANAGER_SLACK_CHANNEL}|$${ALERTMANAGER_SLACK_CHANNEL}|g"
        -e "s|$${ALERTMANAGER_RUNBOOK_URL}|$${ALERTMANAGER_RUNBOOK_URL}|g"
        /etc/alertmanager/alertmanager.yml > /tmp/alertmanager.yml &&
        exec alertmanager --config.file=/tmp/alertmanager.yml
    environment:
      ALERTMANAGER_SLACK_WEBHOOK_URL: ${ALERTMANAGER_SLACK_WEBHOOK_URL:?required}
      ALERTMANAGER_SLACK_CHANNEL: ${ALERTMANAGER_SLACK_CHANNEL:?required}
      ALERTMANAGER_RUNBOOK_URL: ${ALERTMANAGER_RUNBOOK_URL:?required}
''',
        encoding="utf-8",
    )

    cfg = tmp_path / "alertmanager.yml"
    cfg.write_text(
        '''
receivers:
  - name: sre
    slack_configs:
      - api_url: ${ALERTMANAGER_SLACK_WEBHOOK_URL}
        channel: ${ALERTMANAGER_SLACK_CHANNEL}
        text: 'Runbook: ${ALERTMANAGER_RUNBOOK_URL}'
''',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_PATH", compose)
    monkeypatch.setattr(checker, "ALERTMANAGER_CONFIG_PATH", cfg)

    code, _ = run_checker_main(checker)
    assert code == 0


def test_checker_fails_without_render_then_exec_flow(tmp_path, monkeypatch):
    checker = load_ci_checker("check_alertmanager_runtime_config.py")

    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        '''
services:
  alertmanager:
    command:
      - --config.file=/etc/alertmanager/alertmanager.yml
    environment:
      ALERTMANAGER_SLACK_WEBHOOK_URL: x
''',
        encoding="utf-8",
    )

    cfg = tmp_path / "alertmanager.yml"
    cfg.write_text("api_url: ${ALERTMANAGER_SLACK_WEBHOOK_URL}\n", encoding="utf-8")

    monkeypatch.setattr(checker, "COMPOSE_PATH", compose)
    monkeypatch.setattr(checker, "ALERTMANAGER_CONFIG_PATH", cfg)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "render /etc/alertmanager/alertmanager.yml into /tmp/alertmanager.yml" in stderr


def test_checker_fails_when_required_vars_missing(tmp_path, monkeypatch):
    checker = load_ci_checker("check_alertmanager_runtime_config.py")

    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        '''
services:
  alertmanager:
    command:
      - >-
        sed
        -e "s|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|g"
        /etc/alertmanager/alertmanager.yml > /tmp/alertmanager.yml &&
        exec alertmanager --config.file=/tmp/alertmanager.yml
    environment:
      ALERTMANAGER_SLACK_WEBHOOK_URL: x
''',
        encoding="utf-8",
    )

    cfg = tmp_path / "alertmanager.yml"
    cfg.write_text("channel: ${ALERTMANAGER_SLACK_CHANNEL}\n", encoding="utf-8")

    monkeypatch.setattr(checker, "COMPOSE_PATH", compose)
    monkeypatch.setattr(checker, "ALERTMANAGER_CONFIG_PATH", cfg)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "missing variables" in stderr


def test_checker_fails_when_render_tokens_missing(tmp_path, monkeypatch):
    checker = load_ci_checker("check_alertmanager_runtime_config.py")

    compose = tmp_path / "docker-compose.prod.yaml"
    compose.write_text(
        '''
services:
  alertmanager:
    command:
      - >-
        sed
        -e "s|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|$${ALERTMANAGER_SLACK_WEBHOOK_URL}|g"
        /etc/alertmanager/alertmanager.yml > /tmp/alertmanager.yml &&
        exec alertmanager --config.file=/tmp/alertmanager.yml
    environment:
      ALERTMANAGER_SLACK_WEBHOOK_URL: x
      ALERTMANAGER_SLACK_CHANNEL: x
''',
        encoding="utf-8",
    )

    cfg = tmp_path / "alertmanager.yml"
    cfg.write_text(
        '''
receivers:
  - name: sre
    slack_configs:
      - api_url: ${ALERTMANAGER_SLACK_WEBHOOK_URL}
        channel: ${ALERTMANAGER_SLACK_CHANNEL}
''',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "COMPOSE_PATH", compose)
    monkeypatch.setattr(checker, "ALERTMANAGER_CONFIG_PATH", cfg)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "missing runtime render tokens" in stderr
