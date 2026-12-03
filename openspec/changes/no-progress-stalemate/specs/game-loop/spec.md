## MODIFIED Requirements

### Requirement: Turn resolution pipeline
Each turn SHALL follow this pipeline: (1) **Window** — the action window is open for declarations, state fetches, dice-state fetches, and assignments against the turn's start-of-turn state; attack/contest declarations materialize as server-tracked combat steps addressable in-window, and staged combat steps (contested pairings, occupied-hex sub-resolutions) expose per-step dice for the troops committed/present at that step and accept per-step index assignments. (2) **Resolve intents** — after the window closes (deadline or early resolution), the server resolves all declared intents simultaneously from start-of-turn positions: validate move/retreat intents against start-of-turn state, form/advance attack units, resolve combat and any remaining pending steps deterministically (applying timeout/forfeit rules per step), apply resulting movement, occupancy, and ownership changes, and apply any 2-player mutual capital swap at end of resolution. (3) **Income** — award territory income and spawn new troops at current designated capitals per economy rules (evaluated against post-resolution/post-swap state); troops spawned by this step SHALL NOT act until the next turn. (4) **Win check & advance** — evaluate elimination (0 troops after income) and win/draw conditions, persist the turn outcome, and advance to the next turn or end the match. After win check, if the match remains ACTIVE, the server SHALL evaluate no-progress stalemate: increment a per-match no-progress counter when the resolved turn produced no meaningful progress, reset it to 0 on meaningful progress, and end the match by tiebreaker when the counter reaches the configured threshold. Defenders SHALL NOT be required to submit any input for occupied-hex combat resolution beyond the attacker's assignment (defenders roll no assignment of their own); contested-entry pairings require assignments from both participating sides.

#### Scenario: Defender needs no input
- **WHEN** a player's troops are attacked during a turn
- **THEN** the server rolls defense dice and resolves the combat without any action from the defending player

#### Scenario: Income spawns after resolution
- **WHEN** a turn resolves and a player is eligible for income
- **THEN** the awarded troops are spawned at the player's current designated capital after intent resolution (and any applicable swap) and ownership updates, and those spawned troops are available to act only in the following turn

#### Scenario: Meaningful progress resets no-progress counter
- **WHEN** a resolved turn changes ownership, spawns or kills troops, captures/swaps a capital, or eliminates a player
- **THEN** the match `no_progress_turns` counter resets to 0

#### Scenario: No-progress turn increments counter
- **WHEN** a resolved turn produces no meaningful progress
- **THEN** the match `no_progress_turns` counter increments by 1

#### Scenario: No-progress threshold ends match
- **WHEN** `no_progress_turns` reaches the configured threshold after a resolved turn and the match is still ACTIVE
- **THEN** the server ends the match using the domination no-progress tiebreaker and records a no-progress end reason