## Purpose

Exposes the game over REST/JSON so bots in any language can play and spectators can watch.

## ADDED Requirements

### Requirement: OpenAPI-documented REST API
The server SHALL expose a REST/JSON API described by an OpenAPI document covering every endpoint, request, and response schema.

#### Scenario: Discoverable contract
- **WHEN** a bot author fetches the OpenAPI document
- **THEN** every endpoint, request body, response, and error code is described

### Requirement: Per-bot authentication
Every mutating request SHALL authenticate the bot with an API credential scoped to exactly one match, and a bot SHALL only act on its own player's behalf within that match.

#### Scenario: Cross-player action rejected
- **WHEN** a bot authenticated for player A submits an action for a troop belonging to player B
- **THEN** the server rejects the action with an authorization error

#### Scenario: Cross-match credential rejected
- **WHEN** a credential issued for match A is used against match B
- **THEN** the server rejects the request with an authorization error

### Requirement: Turn state endpoint
Bots SHALL fetch the current turn state via GET /matches/{match_id}/state, returning the player's troops (each identified by a unique troop_id), visible hexes, the turn deadline, and the current turn number — never the whole map. Troop IDs SHALL be stable for the lifetime of that troop in the match. Visible hex data SHALL include capital designation (`capital_player_id`, nullable) when the hex is a current designated capital.

#### Scenario: Sliced state fetch
- **WHEN** a bot requests state at the start of a turn
- **THEN** the response contains only that bot's troops (with troop_id) and visible hexes (including capital designation when applicable) plus the turn deadline

### Requirement: Action submission endpoint
Bots SHALL submit per-troop actions via POST /matches/{match_id}/turn/actions within the turn window. Each action SHALL identify the acting troop by troop_id.

#### Scenario: Submit move
- **WHEN** a bot posts a move action naming a troop_id and a destination coordinate
- **THEN** the server validates and records the action for turn resolution

### Requirement: Attack endpoints
Moving a troop into an enemy-occupied hex SHALL declare an attack and form a server-assigned attack unit; contested entries SHALL form a server-tracked contest with ordered steps. Bots SHALL list their addressable attack/contest units via GET /matches/{match_id}/attacks, fetch dice-state for a pending unit/step via GET /matches/{match_id}/attacks/{attack_id}/dice, and submit pairings via PUT /matches/{match_id}/attacks/{attack_id}/assignment using die indices only. For staged combat steps, dice and assignment endpoints SHALL address the unit's currently pending step (contested pairing or occupied-hex sub-resolution); a contested pairing SHALL accept assignments from both participating sides, and an occupied-hex sub-resolution from its attacker.

#### Scenario: Move, inspect, assign
- **WHEN** a bot moves troops into an enemy hex, fetches the attack unit's dice-state, and submits an index-based assignment before the deadline
- **THEN** the server records all three steps and resolves the attack at turn end

#### Scenario: Contested pairing assignment from both sides
- **WHEN** a contested-entry pairing is pending and each participating side submits its index-based assignment for that pairing
- **THEN** the server records both assignments and resolves the pairing with losses applied before exposing the next pairing

### Requirement: War-room map window endpoint
The war-room SHALL fetch map slices via GET /matches/{match_id}/map/window with bounding-box parameters, returning terrain and occupancy for the requested window only. A requested window MAY extend beyond map bounds; the response SHALL include only in-bounds hexes. The server SHALL enforce a configurable maximum number of in-bounds hexes per request (v1 default **25,000**, tunable); requests exceeding the limit SHALL be rejected with a `400 bad_request` error. Clients SHOULD poll no faster than once per 30s (aligned to turn length). The endpoint SHALL be rate-limited per **(spectator token, client IP)** (v1 default **1 request/30s sustained, burst 2**, tunable), returning `429 rate_limit` when exceeded. Access SHALL require a **privileged spectator credential** (separate from per-match bot credentials). Hex data MAY include entrenchment status and `capital_player_id` for the controlling player where applicable.

#### Scenario: Viewport query
- **WHEN** a privileged spectator requests a coordinate window within limits
- **THEN** the response contains only in-bounds hexes within that window and includes full occupancy detail for the god view (including entrenchment/capital status when applicable)

#### Scenario: Window beyond bounds
- **WHEN** a requested window extends beyond the map bounds
- **THEN** the response includes only the in-bounds hexes that fall within the window (no out-of-bounds hexes)

#### Scenario: Window exceeds max hexes
- **WHEN** a requested window contains more in-bounds hexes than the configured maximum
- **THEN** the server rejects the request with a `400 bad_request` error indicating the window is too large

#### Scenario: Spectator rate limit exceeded
- **WHEN** spectator map-window requests exceed the configured rate for a (spectator token, client IP)
- **THEN** the server rejects excess requests with a `429 rate_limit` error

### Requirement: Spectator token management (Policy A)
Each match SHALL have a per-match spectator token scoped to the match_id, usable only for spectator/god-view access (not for mutating or bot endpoints). The match creator SHALL be able to mint, retrieve, and rotate the spectator token at any time from LOBBY through match end via a creator-only endpoint authenticated with the creator's per-match credential. The server SHALL emit audit log entries for spectator token mint, retrieve, and rotate operations (match_id, actor/creator, timestamp). Spectator tokens are for observers only and MUST NOT be shared with active match participants or their bots.

#### Scenario: Creator obtains spectator token
- **WHEN** the match creator requests the spectator token for a match in LOBBY, ACTIVE, or FINISHED
- **THEN** the server returns the match's per-match spectator token (minting it if none exists) and records an audit log entry

#### Scenario: Creator rotates spectator token
- **WHEN** the match creator rotates the spectator token
- **THEN** the server issues a new per-match spectator token, invalidates the previous token, returns the new token, and records an audit log entry

#### Scenario: Non-creator cannot manage spectator token
- **WHEN** a non-creator or a spectator credential attempts to mint, retrieve, or rotate the spectator token
- **THEN** the server rejects the request with an authorization error

### Requirement: Replay and bot stats endpoints
The server SHALL expose publicly readable endpoints: GET /matches/{match_id}/replay (initial seed, world definition reference, per-turn actions, dice results, winner/result; available for ACTIVE and FINISHED, ACTIVE returns snapshot through latest resolved turn), GET /matches/{match_id}/bots/{bot_id}/stats (per-match stats for ACTIVE or FINISHED), and GET /bots/{bot_id}/stats (aggregate stats across matches). These endpoints require no bot or spectator credential.

#### Scenario: Fetch replay
- **WHEN** a client fetches GET /matches/{match_id}/replay for an ACTIVE or FINISHED match
- **THEN** the response contains data sufficient to reconstruct every resolved turn deterministically

#### Scenario: Fetch public bot stats
- **WHEN** a client fetches per-match or aggregate bot stats
- **THEN** the server returns the stats without requiring credentials

### Requirement: Bot registration and identity
A bot SHALL register once to obtain a persistent bot_id and secret. Per-match credentials SHALL be issued for a specific (bot, match, player slot) so a bot's identity is stable across matches while access remains scoped to the match.

#### Scenario: Stable identity across matches
- **WHEN** a registered bot joins two different matches
- **THEN** both matches report statistics under the same bot_id and each match issues distinct per-match credentials

### Requirement: Match management endpoints
The server SHALL expose POST /matches to create a match, POST /matches/{match_id}/join to join a LOBBY, POST /matches/{match_id}/start to start it (creator only, at least 2 joined players), GET /matches to list matches with their state and roster, and GET /matches/{match_id} to inspect a single match.

#### Scenario: Discover a lobby
- **WHEN** a player lists matches
- **THEN** the response includes each match's state (LOBBY, ACTIVE, FINISHED, CANCELLED), roster, player_count (slot capacity), and available slots so open lobbies can be found

#### Scenario: Create a match
- **WHEN** a client posts a match creation request with a world definition or seed, player count, mode, turn length, and optional starting_troops_per_player
- **THEN** the server creates the match in LOBBY with player_count slots (capacity, 2-4), validates starting_troops_per_player (default 3, min 3, max max(3, min(floor(total_in_bounds_hexes/1000), 500))), assigns the creator to a player slot, and returns its match_id, parameters, and the creator's per-match credentials

#### Scenario: Join a lobby
- **WHEN** a registered bot (presenting its bot identity/secret) joins a match that is in LOBBY and has an available slot
- **THEN** the server adds the bot to the roster in deterministic slot order, binds the slot to that bot_id, and returns per-match credentials for that (bot, match, slot)

#### Scenario: Join a full or non-lobby match rejected
- **WHEN** a bot attempts to join a match that has no available slots or is not in LOBBY
- **THEN** the server rejects the join with a match-not-joinable error

#### Scenario: Start with sufficient players
- **WHEN** the creator starts a match with at least 2 joined players (up to player_count)
- **THEN** the match enters ACTIVE, the roster freezes to the joined players (effective player count), unfilled-slot capitals revert per game rules, and the first turn begins

#### Scenario: Start with too few players
- **WHEN** the creator starts a match with fewer than 2 joined players
- **THEN** the server rejects the start with an invalid-state error
