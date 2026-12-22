from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mountain_wars.main import app


def test_war_room_route_and_polling_contract() -> None:
    c = TestClient(app)
    r = c.get("/war-room", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers.get("location") == "/static/war-room.html"

    r2 = c.get("/static/war-room.html")
    assert r2.status_code == 200
    html = r2.text
    # 9.1: canvas viewer polls /map/window every 30s with spectator auth
    assert "<canvas" in html.lower()
    assert "setInterval(fetchWindow, 30000)" in html
    assert "/map/window" in html
    assert "Authorization" in html
    assert "Bearer" in html

    # Served file matches source
    src = Path("src/mountain_wars/static/war-room.html").read_text(encoding="utf-8")
    assert "setInterval(fetchWindow, 30000)" in src
