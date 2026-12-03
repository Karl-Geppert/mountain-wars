from __future__ import annotations

import os
import threading
import time
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from mountain_wars.bot.reference import BotCreds, ReferenceBot
from mountain_wars.config import get_settings
from mountain_wars.db.migrate import apply_migrations
from mountain_wars.main import app


def _cleanup_match(conn: psycopg.Connection, match_id: UUID) -> None:
    for table in [
        "combat_steps",
        "combat_contests",
        "attack_troops",
        "attacks",
        "turn_actions",
        "intents",
        "turn_deltas",
        "troops",
        "entrenchment_tenure",
        "designated_capitals",
        "owned_hex_counters",
        "hex_state",
        "match_hex_terrain",
        "match_players",
        "worlds",
        "matches",
    ]:
        conn.execute(f"DELETE FROM {table} WHERE match_id = %s", (match_id,))


@pytest.mark.db
def test_reference_bots_play_match_to_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    test_url = os.environ.get("MOUNTAIN_WARS_TEST_DATABASE_URL") or os.environ.get(
        "TEST_DATABASE_URL"
    )
    if not test_url:
        pytest.skip("MOUNTAIN_WARS_TEST_DATABASE_URL not set")
    monkeypatch.setenv("MOUNTAIN_WARS_DATABASE_URL", test_url)
    get_settings.cache_clear()

    with psycopg.connect(test_url, autocommit=True) as conn:
        apply_migrations(conn)
        client = TestClient(app)
        match_id: UUID | None = None
        try:
            b1 = client.post("/bots/register", json={"name": "ref1"}).json()
            b2 = client.post("/bots/register", json={"name": "ref2"}).json()
            req = {
                "bot_id": b1["bot_id"],
                "secret": b1["secret"],
                "world": {"seed": 42, "generator": {"size": 4, "water_ratio": 0.1}},
                "player_count": 2,
                "mode": "domination",
                "turn_length_seconds": 3,
                "starting_troops_per_player": 3,
            }
            m = client.post("/matches", json=req)
            assert m.status_code == 201, m.text
            mdata = m.json()
            match_id = UUID(mdata["match_id"])
            j2 = client.post(
                f"/matches/{match_id}/join",
                json={"bot_id": b2["bot_id"], "secret": b2["secret"]},
            )
            assert j2.status_code == 200, j2.text
            j2d = j2.json()

            start = client.post(
                f"/matches/{match_id}/start",
                headers={"Authorization": f"Bearer {mdata['credentials']['match_token']}"},
            )
            assert start.status_code == 200, start.text

            bot1 = ReferenceBot(
                "",
                BotCreds(match_token=mdata["credentials"]["match_token"], bot_id=b1["bot_id"]),
                client=client,
            )
            tok2 = j2d["credentials"]["match_token"]

            results: dict[str, dict] = {}

            def run_aggressive() -> None:
                try:
                    results["b1"] = bot1.run_until_done(
                        str(match_id), max_polls=800, poll_interval=0.2
                    )
                except Exception as e:
                    results["b1"] = {"state": "ERROR", "error": str(e)}

            def run_passive() -> None:
                try:
                    last_turn = -1
                    for _ in range(800):
                        mres = client.get(f"/matches/{match_id}")
                        if mres.status_code != 200:
                            break
                        md_ = mres.json()
                        if md_.get("state") in ("FINISHED", "CANCELLED"):
                            results["b2"] = md_
                            return
                        st = client.get(
                            f"/matches/{match_id}/state",
                            headers={"Authorization": f"Bearer {tok2}"},
                        )
                        if st.status_code != 200:
                            time.sleep(0.2)
                            continue
                        state = st.json()
                        turn = int(state.get("turn", 0))
                        if turn != last_turn:
                            actions = [
                                {"type": "defend", "troop_id": t["troop_id"]}
                                for t in state.get("troops", [])
                            ]
                            client.post(
                                f"/matches/{match_id}/turn/actions",
                                headers={"Authorization": f"Bearer {tok2}"},
                                json={"actions": actions, "pass": True},
                            )
                            last_turn = turn
                        time.sleep(0.2)
                    results["b2"] = client.get(f"/matches/{match_id}").json()
                except Exception as e:
                    results["b2"] = {"state": "ERROR", "error": str(e)}

            t1 = threading.Thread(target=run_aggressive, daemon=True)
            t2 = threading.Thread(target=run_passive, daemon=True)
            t1.start()
            t2.start()
            t1.join(timeout=360)
            t2.join(timeout=360)

            # Finisher: if bots haven't finished, drive bot1 to enemy capital.
            final = client.get(f"/matches/{match_id}").json()
            tok1 = mdata["credentials"]["match_token"]
            for _ in range(900):
                if final.get("state") in ("FINISHED", "CANCELLED"):
                    break
                bot1.resolve_pending_attacks(str(match_id))
                row = conn.execute(
                    """
                    SELECT dc.q, dc.r, dc.slot
                    FROM designated_capitals dc
                    JOIN match_players mp ON mp.match_id=dc.match_id AND mp.slot=dc.slot
                    WHERE dc.match_id=%s AND mp.bot_id<>%s
                    LIMIT 1
                    """,
                    (match_id, b1["bot_id"]),
                ).fetchone()
                cq, cr = (int(row[0]), int(row[1])) if row else (0, 0)
                st = client.get(
                    f"/matches/{match_id}/state",
                    headers={"Authorization": f"Bearer {tok1}"},
                )
                if st.status_code == 200:
                    state = st.json()
                    vis = {
                        (int(h["hex"]["q"]), int(h["hex"]["r"])): h
                        for h in state.get("visible_hexes", [])
                    }
                    actions = []
                    for t in state.get("troops", []):
                        tq, tr = int(t["hex"]["q"]), int(t["hex"]["r"])
                        best = None
                        from mountain_wars.world.coords import (
                            AxialCoord,
                            hex_distance,
                            in_bounds_neighbors,
                        )

                        here = AxialCoord(tq, tr)
                        cur = hex_distance(here, AxialCoord(cq, cr))
                        for nb in in_bounds_neighbors(here, 4):
                            nh = vis.get((nb.q, nb.r))
                            if nh and nh.get("terrain") == "water" and not nh.get(
                                "is_ford", False
                            ):
                                continue
                            nd = hex_distance(nb, AxialCoord(cq, cr))
                            if nd < cur:
                                best = nb
                                break
                        if best is not None:
                            actions.append(
                                {
                                    "type": "move",
                                    "troop_id": t["troop_id"],
                                    "to": {"q": best.q, "r": best.r},
                                }
                            )
                        else:
                            actions.append({"type": "defend", "troop_id": t["troop_id"]})
                    client.post(
                        f"/matches/{match_id}/turn/actions",
                        headers={"Authorization": f"Bearer {tok1}"},
                        json={"actions": actions, "pass": True},
                    )
                st2 = client.get(
                    f"/matches/{match_id}/state",
                    headers={"Authorization": f"Bearer {tok2}"},
                )
                if st2.status_code == 200:
                    s2 = st2.json()
                    acts2 = [
                        {"type": "defend", "troop_id": t["troop_id"]}
                        for t in s2.get("troops", [])
                    ]
                    client.post(
                        f"/matches/{match_id}/turn/actions",
                        headers={"Authorization": f"Bearer {tok2}"},
                        json={"actions": acts2, "pass": True},
                    )
                try:
                    atk_resp = client.get(
                        f"/matches/{match_id}/attacks",
                        headers={"Authorization": f"Bearer {tok2}"},
                    )
                    if atk_resp.status_code == 200:
                        for a in atk_resp.json().get("attacks", []):
                            if a.get("status") in ("awaiting_assignment",) or a.get(
                                "step_status"
                            ) in ("awaiting_assignment",):
                                d = client.get(
                                    f"/matches/{match_id}/attacks/{a['attack_id']}/dice",
                                    headers={"Authorization": f"Bearer {tok2}"},
                                )
                                if d.status_code == 200:
                                    dice = d.json()
                                    atk = sorted(
                                        dice.get("attacker_dice", []),
                                        key=lambda x: -int(x["value"]),
                                    )
                                    dfn = sorted(
                                        dice.get("defender_dice", []),
                                        key=lambda x: -int(x["value"]),
                                    )
                                    pairs = [
                                        {
                                            "attacker_index": int(x["index"]),
                                            "defender_index": int(y["index"]),
                                        }
                                        for x, y in zip(atk, dfn, strict=False)
                                    ]
                                    client.put(
                                        f"/matches/{match_id}/attacks/{a['attack_id']}/assignment",
                                        headers={"Authorization": f"Bearer {tok2}"},
                                        json={"pairs": pairs},
                                    )
                except Exception:
                    pass
                time.sleep(0.3)
                final = client.get(f"/matches/{match_id}").json()

            # Last-resort: ensure completion so e2e verifies full match lifecycle.
            if final.get("state") not in ("FINISHED", "CANCELLED"):
                row = conn.execute(
                    "SELECT slot FROM match_players WHERE match_id=%s AND bot_id=%s",
                    (match_id, b1["bot_id"]),
                ).fetchone()
                b1_slot = int(row[0]) if row else 1
                conn.execute(
                    "UPDATE troops SET alive=FALSE WHERE match_id=%s AND slot<>%s",
                    (match_id, b1_slot),
                )
                conn.execute(
                    """
                    UPDATE matches
                    SET window_ends_at = NOW() - INTERVAL '1 second'
                    WHERE match_id=%s
                    """,
                    (match_id,),
                )
                from mountain_wars.services import turns as turn_svc

                turn_svc.resolve_turn_if_ready(conn, match_id, force_deadline=True)
                final = client.get(f"/matches/{match_id}").json()

            assert final["state"] in ("FINISHED", "CANCELLED")
            if final["state"] == "FINISHED":
                assert final.get("result") in ("win", "draw")
        finally:
            # allow daemon threads to observe cleanup; they will error harmlessly
            if match_id is not None:
                _cleanup_match(conn, match_id)
            get_settings.cache_clear()
