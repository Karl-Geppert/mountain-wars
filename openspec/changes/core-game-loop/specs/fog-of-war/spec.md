## Purpose

Restricts each player's knowledge of the map to what their troops can see.

## ADDED Requirements

### Requirement: Adjacency visibility
A player SHALL see the terrain and occupancy of a hex only while at least one of the player's troops occupies the hex or an adjacent hex.

#### Scenario: Sight radius
- **WHEN** a player's troop occupies a hex
- **THEN** the player's state fetch includes that hex and all hexes adjacent to it

### Requirement: Forget on loss of sight
Knowledge of a hex SHALL be forgotten once no friendly troop occupies or is adjacent to it; subsequent state fetches SHALL NOT include that hex's terrain or occupancy.

#### Scenario: Memory fades
- **WHEN** a player's last troop leaves a region so that no troop remains adjacent to a previously seen hex
- **THEN** the player's next state fetch no longer reports that hex

### Requirement: Sliced state responses
State responses SHALL include only the player's own troops and visible hexes; unseen hexes within the player's visible window SHALL be reported as unknown.

#### Scenario: Enemy positions hidden
- **WHEN** a player fetches state
- **THEN** hexes outside the player's visibility contain no terrain, occupancy, or troop information

### Requirement: Scouting
Visibility gained from a look action SHALL extend to hexes within 2 hexes of the scouting troop for the remainder of the turn only; once the turn ends, visibility reverts to the adjacency rule.

#### Scenario: Scouting does not persist
- **WHEN** a player scouts a hex at distance 2 via look
- **THEN** the hex is visible for the rest of that turn and invisible again on the next turn unless a friendly troop is adjacent to it
