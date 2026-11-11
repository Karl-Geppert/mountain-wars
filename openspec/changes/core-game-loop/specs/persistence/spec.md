## Purpose

Stores world definitions and per-turn game state so matches scale to 1M+ hexes and survive restarts.

## ADDED Requirements

### Requirement: World definition storage
The server SHALL persist each match's static world definition (terrain per hex) in PostgreSQL, bulk-loaded at match start from a generated JSON definition.

#### Scenario: Match setup load
- **WHEN** a match starts from a world definition
- **THEN** the definition is loaded into PostgreSQL once and reused for every subsequent turn without regeneration

### Requirement: Per-turn state storage
The server SHALL persist dynamic game state (ownership, troop counts, pending actions) per turn as deltas in PostgreSQL.

#### Scenario: Turn delta write
- **WHEN** a turn resolves
- **THEN** the resulting ownership and troop changes are persisted transactionally before the next turn begins

### Requirement: Windowed coordinate queries
The server SHALL answer map queries by coordinate window (bounding box over axial coordinates) using a composite index on (q, r), and SHALL NOT load the entire map into memory for any operation. A requested window MAY extend beyond map bounds; results SHALL include only in-bounds hexes.

#### Scenario: Large-map window query
- **WHEN** a state or map-window request targets a region of a 1M-hex map
- **THEN** the server reads only the in-bounds hexes in the requested window plus action-affected neighbors (if any)

### Requirement: Transactional owned-hex counters
The server SHALL maintain a per-player owned-hex counter, updated transactionally on every ownership change, so income computation never scans the full map.

#### Scenario: Income without full scan
- **WHEN** income is computed at the start of a turn
- **THEN** the player's territory count is read from the counter rather than counting occupied hexes row by row

### Requirement: Match resume
A match SHALL be resumable from persisted state after a server restart.

#### Scenario: Restart recovery
- **WHEN** the server restarts mid-match
- **THEN** the match resumes from the last persisted turn state without losing ownership, troops, or turn number

### Requirement: Entrenchment tenure tracking
The server SHALL persist per-match control tenure for entrenchment as state per (hex, controlling player) sufficient to determine whether a hex is entrenched for its defender at resolution time, updating tenure on control/occupancy changes and resets on loss of control.

#### Scenario: Tenure persists across turns
- **WHEN** a player continuously controls a hex across turns and the server restarts
- **THEN** the persisted tenure state allows correct entrenchment determination after resume

### Requirement: Designated capitals
The server SHALL persist each player’s current designated capital hex per match (initially bound at start). The designated capital MAY change only when a 2-player mutual capital swap is applied at end of resolution; all capital-dependent logic (income spawn, suspension, capture/swap evaluation, visibility) SHALL use the current designated capital.

#### Scenario: Capital designation persists and can swap
- **WHEN** a 2-player mutual capital swap occurs or the server restarts
- **THEN** the current designated capital for each player is correctly persisted and restored

### Requirement: Match-scoped data
Every persisted row (world state, troop stacks, pending actions, transit, entrenchment tenure, designated capitals) SHALL carry a match_id, and all queries SHALL be filtered by match_id using composite indexes that include it.

#### Scenario: Concurrent matches isolated
- **WHEN** two matches run concurrently on the same server
- **THEN** no query, write, or metric from one match can observe or affect the other match's state
