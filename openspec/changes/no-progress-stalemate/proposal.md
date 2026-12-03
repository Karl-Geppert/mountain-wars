## Why

Matches can stall when remaining players stop making meaningful progress (oscillation, turtling, or hopeless endgames). A deterministic no-progress stalemate rule ends such matches fairly and keeps tournaments/games moving.

## What Changes

- Add a per-match `no_progress_turns` counter; reset on meaningful progress, increment otherwise.
- When `no_progress_turns >= N` (configurable default, e.g. 50), resolve a 5-level tiebreaker among players with >=1 alive troop.
- Tiebreaker order: most owned hexes; most alive troops; most designated capitals currently occupied (active or eliminated players); most other players wiped out (credited eliminations); draw.
- Add elimination attribution tracking (`eliminated_by_slot`) for deterministic "wiped out" credit.
- Expose end reason in match result/replay/stats where appropriate.

## Capabilities

### New Capabilities

<!-- None. -->

### Modified Capabilities

- `game-loop`: add no-progress detection and stalemate termination.
- `game-mode`: add 5-step tiebreaker and elimination attribution.

## Impact

- **Code:** `src/mountain_wars/services/turns.py`, `src/mountain_wars/services/matches.py`, DB migration for counter/attribution fields, replay/stats/result serialization.
- **API/docs:** match result/end reason fields, player rules/bot authoring docs.
- **Tests:** DB tests for no-progress counter reset/increment, tiebreaker levels, elimination attribution.