from __future__ import annotations

from app.lifecycle import runtime


def test_setup_observability_configures_metrics_only(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        runtime, "configure_metrics", lambda *_args, **_kwargs: calls.append("metrics")
    )

    runtime.setup_observability()

    assert calls == ["metrics"]
