from __future__ import annotations

from uuid import uuid4

import structlog

from mountain_wars.services import turns as turn_svc


def test_failing_turn_logs_share_correlation_ids(monkeypatch) -> None:
    match_id = uuid4()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(turn_svc, "resolve_turn_if_ready", boom)
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="req-1", match_id=str(match_id), turn=7)

    captured: list[dict] = []

    def fake_exception(event, **kwargs):
        ctx = structlog.contextvars.get_contextvars()
        captured.append({"event": event, **ctx, **kwargs})

    monkeypatch.setattr(turn_svc.logger, "exception", fake_exception)

    turn_svc.maybe_auto_resolve(object(), match_id)  # type: ignore[arg-type]

    assert any(
        e.get("event") == "turn.resolve.failure"
        and e.get("request_id") == "req-1"
        and e.get("match_id") == str(match_id)
        and e.get("turn") == 7
        for e in captured
    )