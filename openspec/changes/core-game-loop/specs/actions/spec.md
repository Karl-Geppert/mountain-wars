## Purpose

Defines the per-troop actions players may take and their movement constraints.

## ADDED Requirements

### Requirement: Look action
A troop may look; doing so SHALL reveal all hexes within 2 hexes of the troop's hex to the owning player for the remainder of the turn.

#### Scenario: Scout beyond adjacency
- **WHEN** a troop performs a look action
- **THEN** the owning player's state fetches for the remainder of the turn include terrain and occupancy of all hexes within 2 hexes of that troop

### Requirement: Move action
A troop MAY move exactly one hex per turn into an adjacent hex that is land or a ford. Moving into a hex occupied by enemy troops SHALL constitute an attack declaration. Moving into an adjacent hex occupied by friendly troops SHALL be a valid non-attack move/merge (the troop joins the stack at the destination).

#### Scenario: Move onto empty land
- **WHEN** a bot moves a troop to an adjacent empty land hex
- **THEN** the troop occupies the destination hex at turn resolution

#### Scenario: Move into enemy hex declares attack
- **WHEN** a bot moves a troop into an adjacent hex occupied by enemy troops
- **THEN** the move is recorded as an attack declaration and the troop cannot retract it

#### Scenario: Move onto friendly hex merges
- **WHEN** a bot moves a troop into an adjacent hex occupied by friendly troops
- **THEN** the move is recorded as a merge, no attack is declared, and the troop joins the destination stack at turn resolution

### Requirement: Defend action
A troop may defend; a defending troop SHALL hold its position and SHALL contribute a defense die if its hex is attacked.

#### Scenario: Defending troop rolls defense
- **WHEN** a troop's hex is attacked and the troop's action is defend
- **THEN** the troop contributes one defense die to the defense roll

### Requirement: Retreat action
A troop MAY retreat **only** into an adjacent hex occupied by friendly troops. Retreat SHALL NOT be valid into water (except fords), enemy-occupied hexes, or empty hexes. A retreat intent requires the destination to satisfy this condition for application (including at resolution).

#### Scenario: Retreat to friendly hex
- **WHEN** a bot retreats a troop to an adjacent hex containing friendly troops and that condition holds for application at resolution
- **THEN** the troop joins the destination hex at turn resolution

#### Scenario: Retreat onto invalid target rejected
- **WHEN** a bot attempts to retreat a troop to an adjacent empty or enemy-occupied hex
- **THEN** the server rejects the action with an invalid-action error

#### Scenario: Retreat destination vacated holds
- **WHEN** a troop declares a valid retreat at start-of-turn but the destination is no longer occupied by friendly troops at resolution
- **THEN** the retreat fails at resolution and the troop holds its position in its origin hex

### Requirement: Intent validation and simultaneous resolution
Move and retreat intents SHALL be validated against start-of-turn state when declared and accepted, and SHALL be resolved as simultaneous intents from start-of-turn positions. Action classification (e.g. move-to-empty, merge into friendly, or attack on enemy-occupied hex) is determined by start-of-turn destination state as declared. If an accepted intent cannot be applied at resolution because its destination/conditions are no longer valid under simultaneous resolution, the intent SHALL fail at resolution and the troop SHALL hold its position for that turn (no movement/merge/retreat effect).

#### Scenario: Friendly converging moves merge
- **WHEN** multiple friendly troops declare individually valid move/merge intents to the same passable hex in the same turn
- **THEN** all those intents may succeed and the troops end up stacked in that hex at resolution (subject to each intent remaining applicable)

#### Scenario: Head-on swaps allowed
- **WHEN** troop A moves from hex X to hex Y and troop B moves from hex Y to hex X in the same turn as valid move intents
- **THEN** both intents may resolve successfully as a simultaneous exchange (each troop ends in its intended destination)

#### Scenario: Intent invalidated at resolution holds
- **WHEN** an accepted move or retreat intent cannot be applied at resolution because required conditions are no longer satisfied
- **THEN** the intent fails at resolution and the troop holds its position in its origin hex

### Requirement: Unlimited stacking
A hex SHALL be permitted to hold any number of troops from a single player.

#### Scenario: Stacking troops
- **WHEN** multiple friendly troops move into the same hex over successive turns
- **THEN** all of them occupy the hex together

### Requirement: Rate limiting
The server SHALL rate-limit action submissions per bot and SHALL cap total actions per turn at the number of troops the player controls (one action per troop; `pass` does not consume a troop action). v1 default (tunable): **10 requests/second sustained, burst 20** per match credential, scoped to bot turn-interaction endpoints.

#### Scenario: Rate limit exceeded
- **WHEN** a bot submits actions faster than the configured per-bot rate limit
- **THEN** the server rejects excess submissions with a `429 rate_limit` error and the bot MAY retry within the window

### Requirement: Pass action
A player may pass, declaring they have no further actions for the current turn; passing SHALL NOT consume any troop's action.

#### Scenario: Pass enables early resolution
- **WHEN** every player in a match has passed or had all their troops act
- **THEN** the server MAY resolve the turn early
