## Purpose

Drives the turn lifecycle that all players and bots interact with.

## ADDED Requirements

### Requirement: Initial match state
When a match enters ACTIVE, each joined player (bound to a slot/capital in deterministic roster/slot order) SHALL start with **`starting_troops_per_player`** troops stacked on their bound capital hex (match parameter; **default 3**, **minimum 3**, **maximum `max(3, min(floor(total_in_bounds_hexes / 1000), 500))`** where `total_in_bounds_hexes = 3R(R+1)+1`), and SHALL initially own only that capital hex. The effective player count is the joined roster size at start. For any unfilled slot, its designated capital SHALL revert at start to a normal, non-capital hex retaining its underlying terrain: unowned, with no initial troops and no capital status. Initial troop placement, ownership, and reversions SHALL be reflected in persisted state, owned-hex counters, and the first turn's visible state.

#### Scenario: Match begins at capitals (full roster)
- **WHEN** the first turn begins with all slots filled
- **THEN** every joined player has exactly `starting_troops_per_player` troops on their own capital, owns only that capital hex, and no other starting troops or territory exist

#### Scenario: Partial roster start reverts unfilled capitals
- **WHEN** the creator starts a match with at least 2 joined players but fewer than player_count
- **THEN** each joined player is bound in deterministic roster/slot order to a designated capital and starts with `starting_troops_per_player` troops owning only that capital, and each unfilled slot's designated capital becomes a non-capital unowned hex retaining its underlying terrain with no troops or capital status

#### Scenario: Starting troops bounds
- **WHEN** a match is created with `starting_troops_per_player` outside the allowed range for its map
- **THEN** the server rejects the creation with a `bad_request` error

### Requirement: Timed single-window turns
Each turn SHALL run within a single configurable time window (default 30 seconds) during which a player may declare actions, fetch dice-state, and submit dice assignments.

#### Scenario: Turn deadline
- **WHEN** the turn window expires
- **THEN** the server stops accepting actions for that turn and begins resolution for the turn

### Requirement: Turn resolution pipeline
Each turn SHALL follow this pipeline: (1) **Window** — the action window is open for declarations, state fetches, dice-state fetches, and assignments against the turn's start-of-turn state. (2) **Resolve intents** — after the window closes (deadline or early resolution), the server resolves all declared intents simultaneously from start-of-turn positions: validate move/retreat intents against start-of-turn state, form attack units, resolve combat and assignments (including deterministic sequencing where required), apply resulting movement, occupancy, and ownership changes, and apply any 2-player mutual capital swap at end of resolution. (3) **Income** — award territory income and spawn new troops at current designated capitals per economy rules (evaluated against post-resolution/post-swap state); troops spawned by this step SHALL NOT act until the next turn. (4) **Win check & advance** — evaluate elimination (0 troops after income) and win/draw conditions, persist the turn outcome, and advance to the next turn or end the match. Defenders SHALL NOT be required to submit any input for combat resolution.

#### Scenario: Defender needs no input
- **WHEN** a player's troops are attacked during a turn
- **THEN** the server rolls defense dice and resolves the combat without any action from the defending player

#### Scenario: Income spawns after resolution
- **WHEN** a turn resolves and a player is eligible for income
- **THEN** the awarded troops are spawned at the player's current designated capital after intent resolution (and any applicable swap) and ownership updates, and those spawned troops are available to act only in the following turn

### Requirement: Per-troop action limit
Each troop SHALL be eligible to perform at most one action per turn.

#### Scenario: Troop cannot act twice
- **WHEN** a bot submits a second action for a troop that already acted in the current turn
- **THEN** the server rejects the second action with an invalid-action error

### Requirement: Early resolution when all players pass
The server may end a turn early when every player has declared they have no further actions, and SHALL resolve the turn immediately when it does so.

#### Scenario: All players done
- **WHEN** every player in a match has either submitted all actions or passed
- **THEN** the server resolves the turn immediately without waiting for the window to expire

### Requirement: Post-turn seed disclosure
After resolution, the server SHALL disclose the RNG seed used for that turn so clients can independently reproduce and verify all dice rolls.

#### Scenario: Roll audit
- **WHEN** a turn resolves
- **THEN** the turn result includes the seed, and re-rolling with that seed reproduces every die value from that turn

### Requirement: Match lifecycle
A match SHALL progress through the states LOBBY, ACTIVE, FINISHED, and CANCELLED. A match SHALL enter ACTIVE when its creator starts it with at least 2 players, FINISHED when a win condition is met, and CANCELLED when an unstarted lobby expires.

#### Scenario: Match creation
- **WHEN** a match is created with all parameters
- **THEN** the match enters LOBBY and accepts player registrations

#### Scenario: Game begins
- **WHEN** the creator starts the match with a roster of at least 2 players
- **THEN** the match enters ACTIVE and the roster is frozen

### Requirement: Lobby joining
Players and bots MAY join a match while it is in LOBBY; once the match is ACTIVE, no new players SHALL be able to join.

#### Scenario: Join during lobby
- **WHEN** a player registers before the first turn begins
- **THEN** the server adds them to the match roster

#### Scenario: Join after start rejected
- **WHEN** a player attempts to join an ACTIVE match
- **THEN** the server rejects the registration with a match-not-joinable error

### Requirement: Match creation parameters
A match SHALL be created with a world definition (or a seed plus generator parameters), a player count, a game mode, and a turn length, and SHALL run with exactly those parameters.

#### Scenario: Parameterized creation
- **WHEN** a match is created with a seed, player count, mode, and turn length
- **THEN** every turn of the match uses those parameters

### Requirement: Match start trigger
A match SHALL leave LOBBY only when its creator starts it and the roster has at least 2 joined players (up to player_count). A match MAY start with a partial roster; the effective player count becomes the joined roster size at start.

#### Scenario: Manual start
- **WHEN** the creator starts a lobby with 2 or more joined players
- **THEN** the match enters ACTIVE, the roster freezes to the joined players, and the first turn begins

#### Scenario: Start with partial roster
- **WHEN** the creator starts a lobby with 2 joined players in a match with player_count greater than 2
- **THEN** the match enters ACTIVE with 2 effective players and unfilled-slot capitals reverted per the initial match state rules

### Requirement: Lobby expiry
A LOBBY match SHALL expire after a configurable timeout (default 24 hours) and SHALL transition to CANCELLED.

#### Scenario: Unstarted lobby expires
- **WHEN** a lobby reaches its expiry timeout without being started
- **THEN** the match is cancelled and excluded from joinable listings

### Requirement: Inactive player defaults
A player who submits no actions for a turn SHALL have all of their troops hold position (equivalent to defend), and their unassigned attacks SHALL be repelled at the deadline.

#### Scenario: AFK bot holds
- **WHEN** a bot submits nothing during a turn window
- **THEN** its troops defend their hexes and any attacks it declared without assignment are repelled
