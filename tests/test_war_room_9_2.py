from __future__ import annotations

import json
import subprocess
from pathlib import Path


def test_war_room_tiling_and_aggregation() -> None:
    html = Path("src/mountain_wars/static/war-room.html").read_text(encoding="utf-8")
    assert "tileBounds" in html
    assert "aggregate" in html

    # Extract tileBounds function and evaluate compliance for a 1M-hex-scale view.
    # A radius-577 hex map has ~1,000,000 hexes; a zoomed-out bbox can be huge.
    start = html.index("function tileBounds")
    # grab until next function (fetchWindow)
    end = html.index("let tileCursor")
    fn = html[start:end]
    script = f"""
{fn}
const b = {{q_min:-600,q_max:600,r_min:-600,r_max:600}};
const tiles = tileBounds(b, 25000);
const ok = tiles.length > 1 && tiles.every(t => (t.q_max-t.q_min+1)*(t.r_max-t.r_min+1) <= 25000);
console.log(JSON.stringify({{ok, tiles: tiles.length}}));
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout.strip())
    assert out["ok"] is True
    assert out["tiles"] > 1
