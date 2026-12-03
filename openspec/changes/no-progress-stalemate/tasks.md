## 1. Schema and model

- [x] 1.1 Add DB migration for `matches.no_progress_turns`, `matches.no_progress_threshold`, `matches.end_reason`, and `match_players.eliminated_by_slot`; verify migration applies on test DB.
- [x] 1.2 Update match creation/service models to store default no-progress threshold and expose end reason; verify create/get match includes fields where appropriate.

## 2. Turn resolution and tiebreaker

- [x] 2.1 Implement no-progress detection (ownership/troop/capital/elimination changes) and counter reset/increment in turn resolution; verify a test increments on no-progress turn and resets on progress.
- [x] 2.2 Implement 5-level tiebreaker among players with >=1 alive troop (owned hexes, alive troops, occupied designated capitals including eliminated players, credited eliminations, draw) and set `end_reason=no_progress_tiebreaker`; verify tests cover each level.
- [x] 2.3 Implement deterministic elimination attribution (`eliminated_by_slot`) on elimination; verify a test records credited eliminator.

## 3. API/docs

- [x] 3.1 Expose `end_reason` (and relevant fields) in match/replay responses; verify existing contract tests updated/pass.
- [x] 3.2 Update docs (`docs/PLAYER_RULES.md`, `docs/BOT_AUTHORING.md`, `docs/FUTURE_IDEAS.md` if needed) for stalemate/tiebreaker rules; verify docs match spec.