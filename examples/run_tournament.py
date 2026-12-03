"""Run a small local tournament: create a match, join bots with different strategies.

Example:
  python examples/run_tournament.py --base-url http://localhost:8000 \
    --strategies greedy,aggressive,defensive,explorer
"""

from __future__ import annotations

import argparse
import threading
import time

import httpx

from mountain_wars.bot.reference import BotCreds, ReferenceBot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--strategies", default="greedy,aggressive", help="Comma-separated strategies")
    ap.add_argument("--size", type=int, default=4)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--turn-seconds", type=int, default=5)
    ap.add_argument("--poll-interval", type=float, default=0.5)
    ap.add_argument("--max-polls", type=int, default=2000)
    args = ap.parse_args()

    strategies = [s.strip() for s in args.strategies.split(",") if s.strip()]
    if len(strategies) < 2 or len(strategies) > 4:
        raise SystemExit("Provide 2-4 strategies")

    base = args.base_url.rstrip("/")
    c = httpx.Client(timeout=15.0)

    # Register bots
    bots = []
    for i, strat in enumerate(strategies):
        b = c.post(f"{base}/bots/register", json={"name": f"t-{strat}-{i}"}).json()
        bots.append({"reg": b, "strategy": strat, "label": f"{strat}-{i}"})

    # Create match with first bot
    m = c.post(
        f"{base}/matches",
        json={
            "bot_id": bots[0]["reg"]["bot_id"],
            "secret": bots[0]["reg"]["secret"],
            "world": {"seed": args.seed, "generator": {"size": args.size, "water_ratio": 0.1}},
            "player_count": len(bots),
            "mode": "domination",
            "turn_length_seconds": args.turn_seconds,
            "starting_troops_per_player": 3,
        },
    )
    m.raise_for_status()
    md = m.json()
    match_id = md["match_id"]
    bots[0]["token"] = md["credentials"]["match_token"]
    print(f"match {match_id}")
    for b in bots:
        print(f"  {b['label']}: bot_id={b['reg']['bot_id']}")

    # Join others
    for b in bots[1:]:
        j = c.post(
            f"{base}/matches/{match_id}/join",
            json={"bot_id": b["reg"]["bot_id"], "secret": b["reg"]["secret"]},
        )
        j.raise_for_status()
        b["token"] = j.json()["credentials"]["match_token"]

    # Start
    s = c.post(
        f"{base}/matches/{match_id}/start",
        headers={"Authorization": f"Bearer {bots[0]['token']}"},
    )
    s.raise_for_status()
    print("started")

    spec = c.get(
        f"{base}/matches/{match_id}/spectator-token",
        headers={"Authorization": f"Bearer {bots[0]['token']}"},
    ).json()
    print(f"war-room: {base}/war-room")
    print(f"spectator_token: {spec.get('spectator_token')}")

    results: dict[str, dict] = {}

    def run_bot(binfo: dict) -> None:
        bot = ReferenceBot(
            base, BotCreds(match_token=binfo["token"]), strategy=binfo["strategy"]
        )
        try:
            results[binfo["label"]] = bot.run_until_done(
                match_id, max_polls=args.max_polls, poll_interval=args.poll_interval
            )
        except Exception as e:
            results[binfo["label"]] = {"state": "ERROR", "error": str(e)}
        finally:
            bot.close()

    threads = [threading.Thread(target=run_bot, args=(b,), daemon=True) for b in bots]
    for t in threads:
        t.start()

    # Monitor
    try:
        while True:
            info = c.get(f"{base}/matches/{match_id}").json()
            st = info.get("state")
            turn = info.get("turn")
            print(f"state={st} turn={turn}")
            if st in ("FINISHED", "CANCELLED"):
                print("result:", info.get("result"), "winner:", info.get("winner_player_id"))
                break
            time.sleep(2)
    except KeyboardInterrupt:
        print("interrupted")

    for t in threads:
        t.join(timeout=5)

    info = c.get(f"{base}/matches/{match_id}").json()
    roster = info.get("roster", [])
    winner_pid = info.get("winner_player_id")
    print("\n=== Summary ===")
    for b in bots:
        reg = b["reg"]["bot_id"]
        slot_info = next((r for r in roster if r.get("bot_id") == reg), {})
        pid = slot_info.get("player_id")
        mark = " WINNER" if pid and pid == winner_pid else ""
        print(f"{b['label']}: bot_id={reg} player_id={pid}{mark}")
    c.close()


if __name__ == "__main__":
    main()