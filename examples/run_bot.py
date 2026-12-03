"""Run a reference bot against an existing match.

Example:
  python examples/run_bot.py --base-url http://localhost:8000 --match-id <id> --token <match_token>
"""

from __future__ import annotations

import argparse
import time

from mountain_wars.bot.reference import BotCreds, ReferenceBot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--match-id", required=True)
    ap.add_argument("--token", required=True, help="match_token for this bot/player")
    ap.add_argument("--poll-interval", type=float, default=1.0)
    ap.add_argument(
        "--strategy",
        default="greedy",
        choices=["greedy", "aggressive", "defensive", "explorer"],
        help="Bot strategy",
    )
    args = ap.parse_args()

    bot = ReferenceBot(args.base_url, BotCreds(match_token=args.token), strategy=args.strategy)
    print(
        f"Running bot against match {args.match_id} at {args.base_url} strategy={args.strategy}"
    )
    try:
        while True:
            m = bot.get_match(args.match_id)
            state = m.get("state")
            turn = m.get("turn")
            print(f"match state={state} turn={turn}")
            if state in ("FINISHED", "CANCELLED"):
                print("done:", m.get("result"), "winner=", m.get("winner_player_id"))
                return
            try:
                res = bot.play_turn(args.match_id)
                accepted = res.get("accepted", [])
                rejected = res.get("rejected", [])
                print(f"  actions accepted={len(accepted)} rejected={len(rejected)}")
                if accepted:
                    print("  accepted:", [(a.get("type"), a.get("troop_id")) for a in accepted[:3]])
                if rejected:
                    print("  rejected:", rejected[:2])
            except Exception as e:
                print("turn error:", e)
            time.sleep(args.poll_interval)
    except KeyboardInterrupt:
        print("stopped")
    finally:
        bot.close()


if __name__ == "__main__":
    main()