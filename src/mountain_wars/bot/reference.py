"""Reference Mountain Wars bot (task 10.1)."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

from mountain_wars.world.coords import AxialCoord, hex_distance, in_bounds_neighbors


@dataclass
class BotCreds:
    match_token: str
    bot_id: str | None = None
    player_id: str | None = None


class ReferenceBot:
    """Reference bot with selectable simple strategies."""

    def __init__(
        self,
        base_url: str,
        creds: BotCreds,
        *,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
        strategy: str = "greedy",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.creds = creds
        self.client = client or httpx.Client(timeout=timeout)
        self._owns_client = client is None
        self.strategy = strategy
        self._rng = random.Random(0)
        self._last_pos: dict[str, tuple[int, int]] = {}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.creds.match_token}"}

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def get_match(self, match_id: str) -> dict[str, Any]:
        r = self.client.get(f"{self.base_url}/matches/{match_id}")
        r.raise_for_status()
        return r.json()

    def get_state(self, match_id: str) -> dict[str, Any]:
        r = self.client.get(f"{self.base_url}/matches/{match_id}/state", headers=self._headers())
        r.raise_for_status()
        return r.json()

    def submit_actions(
        self, match_id: str, actions: list[dict[str, Any]], declare_pass: bool = False
    ) -> dict[str, Any]:
        r = self.client.post(
            f"{self.base_url}/matches/{match_id}/turn/actions",
            headers=self._headers(),
            json={"actions": actions, "pass": declare_pass},
        )
        r.raise_for_status()
        return r.json()

    def list_attacks(self, match_id: str) -> dict[str, Any]:
        r = self.client.get(f"{self.base_url}/matches/{match_id}/attacks", headers=self._headers())
        r.raise_for_status()
        return r.json()

    def get_dice(self, match_id: str, attack_id: str) -> dict[str, Any]:
        r = self.client.get(
            f"{self.base_url}/matches/{match_id}/attacks/{attack_id}/dice", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def submit_assignment(
        self, match_id: str, attack_id: str, pairs: list[dict[str, int]]
    ) -> dict[str, Any]:
        r = self.client.put(
            f"{self.base_url}/matches/{match_id}/attacks/{attack_id}/assignment",
            headers=self._headers(),
            json={"pairs": pairs},
        )
        r.raise_for_status()
        return r.json()

    def _greedy_pairs(self, dice: dict[str, Any]) -> list[dict[str, int]]:
        atk = sorted(
            dice.get("attacker_dice", []), key=lambda d: (-int(d["value"]), int(d["index"]))
        )
        dfn = sorted(
            dice.get("defender_dice", []), key=lambda d: (-int(d["value"]), int(d["index"]))
        )
        pairs = []
        for a, d in zip(atk, dfn, strict=False):
            pairs.append({"attacker_index": int(a["index"]), "defender_index": int(d["index"])})
        return pairs

    def resolve_pending_attacks(self, match_id: str) -> None:
        try:
            data = self.list_attacks(match_id)
        except Exception:
            return
        for atk in data.get("attacks", []):
            status = atk.get("status")
            step_status = atk.get("step_status")
            if status not in ("awaiting_assignment",) and step_status not in (
                "awaiting_assignment",
            ):
                continue
            attack_id = atk["attack_id"]
            try:
                dice = self.get_dice(match_id, attack_id)
                pairs = self._greedy_pairs(dice)
                self.submit_assignment(match_id, attack_id, pairs)
            except Exception:
                continue

    def _choose_actions(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        troops = state.get("troops", [])
        visible = state.get("visible_hexes", [])
        vis_map: dict[tuple[int, int], dict[str, Any]] = {
            (int(h["hex"]["q"]), int(h["hex"]["r"])): h for h in visible
        }
        my_id = state.get("player_id")
        strategy = self.strategy

        enemy_hexes: list[tuple[int, int]] = []
        enemy_caps: list[tuple[int, int]] = []
        frontier: list[tuple[int, int]] = []
        my_cap: tuple[int, int] | None = None
        for k, h in vis_map.items():
            cap = h.get("capital_player_id")
            occ = h.get("occupants", [])
            owner = h.get("owner_player_id")
            enemy_here = any(
                o.get("player_id") != my_id and int(o.get("count", 0)) > 0 for o in occ
            )
            if enemy_here:
                enemy_hexes.append(k)
            if cap and cap != my_id:
                enemy_caps.append(k)
            if cap == my_id:
                my_cap = k
            if owner != my_id:
                frontier.append(k)

        if strategy == "aggressive":
            targets = enemy_caps or enemy_hexes or frontier or [(0, 0)]
        elif strategy == "explorer":
            targets = frontier or enemy_caps or enemy_hexes or [(0, 0)]
        else:  # greedy/defensive default targeting
            targets = enemy_hexes or enemy_caps or frontier or [(0, 0)]

        actions: list[dict[str, Any]] = []
        for i, t in enumerate(troops):
            tid = t["troop_id"]
            q, r = int(t["hex"]["q"]), int(t["hex"]["r"])
            here = AxialCoord(q, r)

            # Strategy: defensive keeps one troop on capital if present
            if strategy == "defensive" and my_cap is not None and i == 0 and (q, r) == my_cap:
                actions.append({"type": "defend", "troop_id": tid})
                continue

            # Strategy: explorer looks more often
            look_chance = 0.5 if strategy == "explorer" else 0.3
            if i == 0 and not enemy_hexes and self._rng.random() < look_chance:
                actions.append({"type": "look", "troop_id": tid})
                continue

            candidates: list[tuple[int, int, int]] = []
            cur_dist = min(hex_distance(here, AxialCoord(*tg)) for tg in targets)
            for nb in in_bounds_neighbors(here, 10**9):
                nh = vis_map.get((nb.q, nb.r))
                if not nh:
                    continue
                terrain = nh.get("terrain")
                if terrain == "water" and not nh.get("is_ford", False):
                    continue
                nd = min(hex_distance(nb, AxialCoord(*tg)) for tg in targets)
                if nd <= cur_dist:
                    candidates.append((nd, nb.q, nb.r))

            last = self._last_pos.get(tid)
            best = None
            if candidates:
                # prefer improving moves, avoid immediate reverse when possible
                improving = [c for c in candidates if c[0] < cur_dist]
                pool = improving or candidates
                non_reverse = [c for c in pool if (c[1], c[2]) != last]
                pick_pool = non_reverse or pool
                pick_pool.sort(key=lambda c: (c[0], c[1], c[2]))
                best = pick_pool[0]

            if best is not None:
                _, nq, nr = best
                self._last_pos[tid] = (q, r)
                actions.append({"type": "move", "troop_id": tid, "to": {"q": nq, "r": nr}})
            else:
                if strategy == "defensive" and my_cap is not None and (q, r) != my_cap:
                    cap_dist = hex_distance(here, AxialCoord(*my_cap))
                    cap_best = None
                    for nb in in_bounds_neighbors(here, 10**9):
                        nh = vis_map.get((nb.q, nb.r))
                        if not nh:
                            continue
                        if nh.get("terrain") == "water" and not nh.get("is_ford", False):
                            continue
                        ndc = hex_distance(nb, AxialCoord(*my_cap))
                        if ndc < cap_dist and (nb.q, nb.r) != last:
                            cap_best = (nb.q, nb.r)
                            break
                    if cap_best:
                        self._last_pos[tid] = (q, r)
                        actions.append(
                            {
                                "type": "move",
                                "troop_id": tid,
                                "to": {"q": cap_best[0], "r": cap_best[1]},
                            }
                        )
                        continue
                self._last_pos[tid] = (q, r)
                actions.append({"type": "defend", "troop_id": tid})
        return actions

    def play_turn(self, match_id: str) -> dict[str, Any]:
        state = self.get_state(match_id)
        self.resolve_pending_attacks(match_id)
        actions = self._choose_actions(state)
        res = self.submit_actions(match_id, actions, declare_pass=True)
        # give server a moment and resolve any attacks that appeared
        for _ in range(3):
            self.resolve_pending_attacks(match_id)
            time.sleep(0.05)
        return res

    def run_until_done(
        self, match_id: str, max_polls: int = 300, poll_interval: float = 0.2
    ) -> dict[str, Any]:
        last_turn = -1
        for _ in range(max_polls):
            try:
                m = self.get_match(match_id)
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    return {"state": "GONE"}
                time.sleep(poll_interval)
                continue
            except Exception:
                time.sleep(poll_interval)
                continue
            if m.get("state") in ("FINISHED", "CANCELLED"):
                return m
            try:
                state = self.get_state(match_id)
            except Exception:
                time.sleep(poll_interval)
                continue
            turn = int(state.get("turn", 0))
            if turn != last_turn:
                try:
                    self.play_turn(match_id)
                except Exception:
                    pass
                last_turn = turn
            else:
                self.resolve_pending_attacks(match_id)
            time.sleep(poll_interval)
        try:
            return self.get_match(match_id)
        except Exception:
            return {"state": "UNKNOWN"}
