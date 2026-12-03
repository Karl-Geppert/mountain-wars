"""Minimal Mountain Wars bot client example.

Usage:
  python examples/minimal_bot.py --base-url http://localhost:8000
"""

from __future__ import annotations

import argparse
import time

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    c = httpx.Client(timeout=10.0)

    # 1) Register two bots
    b1 = c.post(f"{base}/bots/register", json={"name": "bot-a"}).json()
    b2 = c.post(f"{base}/bots/register", json={"name": "bot-b"}).json()

    # 2) Create + join + start match
    m = c.post(
        f"{base}/matches",
        json={
            "bot_id": b1["bot_id"],
            "secret": b1["secret"],
            "world": {"seed": 1, "generator": {"size": 4, "water_ratio": 0.1}},
            "player_count": 2,
            "mode": "domination",
            "turn_length_seconds": 30,
            "starting_troops_per_player": 3,
        },
    ).json()
    match_id = m["match_id"]
    t1 = m["credentials"]["match_token"]
    j2 = c.post(
        f"{base}/matches/{match_id}/join", json={"bot_id": b2["bot_id"], "secret": b2["secret"]}
    ).json()
    t2 = j2["credentials"]["match_token"]
    c.post(f"{base}/matches/{match_id}/start", headers={"Authorization": f"Bearer {t1}"})

    # 3) Simple loop: defend all troops, resolve attacks with greedy index pairing
    tokens = [t1, t2]
    while True:
        info = c.get(f"{base}/matches/{match_id}").json()
        if info["state"] in ("FINISHED", "CANCELLED"):
            print(info)
            break
        for tok in tokens:
            h = {"Authorization": f"Bearer {tok}"}
            s = c.get(f"{base}/matches/{match_id}/state", headers=h)
            if s.status_code != 200:
                continue
            state = s.json()
            actions = [
                {"type": "defend", "troop_id": t["troop_id"]} for t in state.get("troops", [])
            ]
            c.post(
                f"{base}/matches/{match_id}/turn/actions",
                headers=h,
                json={"actions": actions, "pass": True},
            )
            attacks = (
                c.get(f"{base}/matches/{match_id}/attacks", headers=h).json().get("attacks", [])
            )
            for a in attacks:
                if (
                    a.get("status") != "awaiting_assignment"
                    and a.get("step_status") != "awaiting_assignment"
                ):
                    continue
                dice = c.get(
                    f"{base}/matches/{match_id}/attacks/{a['attack_id']}/dice", headers=h
                ).json()
                atk = sorted(dice.get("attacker_dice", []), key=lambda d: -int(d["value"]))
                dfn = sorted(dice.get("defender_dice", []), key=lambda d: -int(d["value"]))
                pairs = [
                    {"attacker_index": int(x["index"]), "defender_index": int(y["index"])}
                    for x, y in zip(atk, dfn, strict=False)
                ]
                c.put(
                    f"{base}/matches/{match_id}/attacks/{a['attack_id']}/assignment",
                    headers=h,
                    json={"pairs": pairs},
                )
        time.sleep(2)


if __name__ == "__main__":
    main()
