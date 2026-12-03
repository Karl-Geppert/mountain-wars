# Bot Authoring Guide (Player Client)

> Status: **scaffold/WIP** (implementation in progress). Canonical sources of truth are the core specs and contract:
> - `openspec/changes/core-game-loop/openapi.yaml` (draft REST/OpenAPI contract)
> - `openspec/changes/core-game-loop/specs/` and `design.md` (rules/decisions)
>
> This guide is intended to be kept in sync with implementation and **validated by end-to-end play tests (M8)**: a bot built following these instructions should be able to join and complete a match.

## Overview

Mountain Wars is a server-authoritative, turn-based strategy game on an axial hex grid with fog of war. Bots are API clients (any language). The server owns all game state and rolls all dice; clients never submit die values.

- **Maps:** hexagonal region of radius `R` centered at `(0,0)`, in-bounds when `max(|q|,|r|,|q+r|) <= R`.
- **Players:** 2–4 slots per match (v1 Domination). Creator may start with `joined >= 2`; unfilled-slot capitals revert to normal non-capital unowned hexes retaining terrain.
- **Turns:** timed window (default 30s). Pipeline per turn: (1) window (declare/fetch/assign) → (2) resolve intents simultaneously from start-of-turn (deterministic sequencing where required) → (3) income → (4) win/elimination/draw check, advance. Spawned income troops cannot act in the award turn.

## Match & credential flow

1. **Create** `POST /matches` (world def or seed+params, `player_count` 2–4, mode, turn length, `starting_troops_per_player` default 3/min 3/max bounded). Creator receives slot and **per-match credentials** bound to `(bot, match, slot)`.
2. **Discover/join:** `GET /matches` (lobbies) and `POST /matches/{match_id}/join` (LOBBY only, available slot) to obtain per-match credentials. Roster freezes at start.
3. **Start:** creator `POST /matches/{match_id}/start` when `joined >= 2`.
4. **Play:** use match-scoped endpoints with your per-match credential. Credentials are not valid across matches or players.

> See `openapi.yaml` for exact request/response schemas, auth schemes, and error codes.

## Reading state

- `GET /matches/{match_id}/state`: your sliced view — own troops (by stable `troop_id`) plus visible hexes, turn/deadline/status, and fields such as `last_turn_seed` and exposed `capital_player_id`/entrenchment where applicable. Hexes outside visibility are unknown (fog-of-war).
- **Fog-of-war:** visibility from hexes occupied by or adjacent to your troops; knowledge is forgotten when no friendly troop is adjacent. `look` grants distance-2 scouting for the remainder of the turn (reverts at turn end).
- Windowed map access is used for spectator/god-view (`GET /matches/{match_id}/map/window`, spectator token, bounded/rate-limited); bots act on their visible state.

## Actions & intents

- **One action per troop per turn** (by `troop_id`), within the turn window and per-turn/per-request limits (v1 defaults: cap = troops controlled; bot requests 10 rps sustained / burst 20 per match credential). `pass` is allowed.
- Action types: `look`, `move`, `defend`, `retreat`, `pass` (submit via `POST /matches/{match_id}/turn/actions` per contract).
- **Validation & timing:** intents are validated against **start-of-turn** state and resolved simultaneously from start-of-turn positions. Classification (move/merge/attack) is based on start-of-turn destination state.
  - `move` to adjacent passable land/ford: to enemy-occupied target declares attack; to friendly-occupied target is a valid merge.
  - Friendly converging moves/merges to same hex can succeed if individually valid; head-on swaps/exchanges allowed per rules.
  - `retreat` valid only into an adjacent hex occupied by friendly troops; if not satisfied at resolution the troop holds position.
  - If an accepted intent becomes inapplicable at resolution, it falls back to **hold position** (default for inactive/AFK as applicable).
- Troops spawned as income are not actionable in the award turn.

## Combat & dice protocol (index-only)

- **Server rolls all dice** (1 per attacking troop, 1 per defending troop). Die values are never accepted from clients.
- Moving/attacking forms attacks per rules; attacks are committed on declaration. Contested/multi-attacker cases resolve in deterministic slot order (see specs: pairwise sequential with cumulative losses for contested entries; sequential sub-resolutions vs occupied hex).
- **Flow:** list attacks (`GET /matches/{match_id}/attacks`) → fetch dice state (`GET /matches/{match_id}/attacks/{attack_id}/dice`, own and opposing dice keyed by **index**) → submit injective **index→index pairing** (`PUT /matches/{match_id}/attacks/{attack_id}/assignment`). Do **not** submit values.
- **Resolution:** higher number wins; **ties favor defender**; unpaired dice unused. Entrenchment: after >3 turns continuous control (T→T+4), defending troops in hex get +1 to defense die results capped at 6 (defense-only).
- **Timeouts:** unassigned attacks at deadline are repelled (troops return to origin). Budget the 30s window for declare + fetch + assign.

## Economy, capitals, and victory (v1 Domination)

- **Income:** 1 base troop if designated capital is not enemy-held, plus 1 troop per 3 owned hexes (configurable), awarded in income step (after resolution/ownership updates), spawned at current designated capital. Total eligible: `1 + floor(owned_hexes/3)`. All income suspended while capital enemy-held (regain by re-invade or vacate). 2-player symmetric mutual capital capture swaps designated capitals at end of step 2 with normal income after swap.
- **Elimination:** 0 troops at end of turn **after income** (respawn possible if eligible). **Last standing wins**; **simultaneous total elimination = draw**. **No-progress stalemate** (default 50 no-progress turns): tiebreak among players with >=1 alive troop by (1) owned hexes, (2) alive troops, (3) occupied designated capitals incl. eliminated players, (4) credited eliminations, (5) draw. `end_reason` indicates normal/no_progress_tiebreaker.
- Capital capture denies income (no instant win in v1). `capital_player_id` identifies current designated capital owner on visible/god-view hexes.

## Determinism, replay, and stats

- Matches are deterministic from seed/inputs: `GET /state` exposes `last_turn_seed`; `GET /matches/{match_id}/replay` (public, ACTIVE snapshot or FINISHED) provides seed/world ref/actions/dice/results for reconstruction/audit.
- Public bot stats: per-match `GET /matches/{match_id}/bots/{bot_id}/stats`, aggregate `GET /bots/{bot_id}/stats` (for self-improvement/comparison).

## Building and validating a bot (M8 gate)

- **Reference:** a reference Python bot (M8) demonstrates the full loop: fetch state → declare actions → fetch dice → submit assignments within window.
- **Validation:** end-to-end tests must play **complete matches to completion** against another bot (exercising move/attack/defend/retreat/look, income/capture/swap/victory) and pass with the contract/integration suites. A minimal example client derived from this guide should be runnable against a local server as part of that validation (keeps instructions honest).

## Quickstart / examples

- **Minimal example client:** `examples/minimal_bot.py` (register, create/join/start, defend+pass loop, greedy dice assignment).
- **Reference bot:** `src/mountain_wars/bot/reference.py` (`ReferenceBot`) - fetches state, declares actions, fetches dice-state, and submits index-based assignments.

```bash
# run server (separately, with DB configured)
uvicorn mountain_wars.main:app --reload

# run minimal example against local server
python examples/minimal_bot.py --base-url http://localhost:8000
```

## Error handling / retries

- `401 unauthorized` / `403 forbidden|cross_match_credential|not_creator`: check credential scope and match/player binding.
- `400 bad_request|invalid_action|invalid_assignment`: fix payload/indices; do not resend die values.
- `409 invalid_state|match_not_joinable|turn_window_closed|troop_already_acted`: re-fetch state and act only on current turn/window.
- `429 rate_limit`: back off and retry within window (bot turn endpoints: 10 req/s sustained, burst 20 per match credential; spectator map window has separate limits).

## Notes

- Treat `openspec/changes/core-game-loop/openapi.yaml` and specs as canonical when behavior changes.
- Keep this guide and the example client aligned with contract/integration/e2e tests.
