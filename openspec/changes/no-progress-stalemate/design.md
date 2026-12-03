## Context

See `proposal.md`. Current turn resolution ends on elimination/draw only; there is no no-progress stalemate. Match players have no elimination attribution. The user agreed to a 5-level tiebreaker with elimination credit tracking.

## Goals / Non-Goals

**Goals:**
- Deterministic no-progress detection and configurable threshold (default 50).
- 5-level tiebreaker among players with >=1 alive troop: owned hexes, alive troops, occupied designated capitals (active or eliminated), credited eliminations, draw.
- Track `eliminated_by_slot` deterministically where possible.
- Expose `end_reason` in match/replay where relevant.

**Non-Goals:**
- Complex attribution heuristics beyond deterministic, explainable rules.
- Changing normal domination/elimination rules.

## Decisions

### Decision: No-progress signal
- **Meaningful progress** if any: hex ownership changed, alive troop count changed for any slot, troop spawned/killed, designated capital changed owner/position/swap, or any player eliminated.
- **Rationale:** simple, observable, deterministic from DB state snapshots.

### Decision: Threshold config
- Add `no_progress_threshold` to match params with default 50 (or `MOUNTAIN_WARS_NO_PROGRESS_THRESHOLD` fallback). Stored on matches.
- **Alternative:** hardcoded. Rejected; tuning needed.

### Decision: Elimination attribution
- Add `match_players.eliminated_by_slot INT NULL`.
- Attribution rule v1: when a player is eliminated, credit the sole other alive player in 2-player; in multi-player, credit the slot with most alive troops on the eliminated player's designated capital at elimination time, else the slot that dealt most troop kills in that turn's combat records if available, else NULL. Deterministic tiebreak by lowest slot number.
- **Rationale:** simple, deterministic, explainable.

### Decision: End reason
- Add `matches.end_reason TEXT NULL` (`normal`, `no_progress_tiebreaker`, `cancelled`, etc.). Include in match/replay responses.

## Risks / Trade-offs

- [Attribution imperfect in complex multi-player combats] → deterministic fallback to NULL; better than no tracking.
- [Threshold too low/high] → configurable; default conservative.
- [Extra DB writes/snapshot comparison] → small per turn; acceptable.

## Migration Plan

- Add migration for `matches.no_progress_turns`, `matches.no_progress_threshold`, `matches.end_reason`, `match_players.eliminated_by_slot`.
- Backfill defaults for existing rows. No destructive changes.