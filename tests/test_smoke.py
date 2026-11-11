"""Smoke tests for M0 scaffold."""

from fastapi.testclient import TestClient

from mountain_wars.main import app, create_app


def test_app_starts_and_health_endpoint_responds() -> None:
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_app_factory() -> None:
    created = create_app()
    assert created.title == "Mountain Wars"
    assert any(getattr(route, "path", None) == "/health" for route in created.routes)
