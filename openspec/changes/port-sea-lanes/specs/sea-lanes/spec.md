## Purpose

Moves troops between port cities over water via multi-turn sea-lane crossings with limited capacity.

## ADDED Requirements

### Requirement: Port designation
A city hex adjacent to water SHALL be designatable as a port, belonging to exactly one body of water.

#### Scenario: Port on a body of water
- **WHEN** a city hex adjacent to water is designated a port
- **THEN** the port is associated with the body of water touching that hex

### Requirement: Crossing declaration
A player may declare a crossing from a port occupied by the player's troops to another port on the same body of water; the server SHALL accept the crossing when the destination port is occupied by friendly troops or is empty.

#### Scenario: Valid crossing
- **WHEN** a bot declares a crossing between two friendly-or-empty ports on the same body of water
- **THEN** the server accepts the crossing and moves the declared troops into transit

#### Scenario: Cross-body crossing rejected
- **WHEN** a bot declares a crossing between ports on different bodies of water
- **THEN** the server rejects the crossing with an invalid-action error

### Requirement: Multi-turn transit
A crossing SHALL take a configurable number of turns (default 2); troops in transit SHALL occupy no hex and SHALL NOT participate in combat while in transit.

#### Scenario: Troops in transit are off-map
- **WHEN** troops are in transit between ports
- **THEN** they appear on no hex, are excluded from fog-of-war visibility, and cannot be attacked

### Requirement: Boat capacity
A crossing SHALL carry at most 5 troops per boat, and a port SHALL support a configurable number of boats; total troops in transit from a port SHALL NOT exceed boats times 5.

#### Scenario: Capacity enforced
- **WHEN** a bot attempts to launch more troops than the port's boats can carry
- **THEN** the server rejects the excess with a capacity error

### Requirement: Landing resolution
On arrival, in-transit troops SHALL occupy the destination port if it is friendly or empty; if the destination became enemy-occupied, the landing SHALL be repelled and the troops SHALL return to the origin port.

#### Scenario: Enemy seized the destination
- **WHEN** an enemy occupies the destination port while the player's troops are in transit
- **THEN** the landing is repelled and the troops return to the origin port at the end of transit

### Requirement: Destination visibility
Troops in transit SHALL be hidden from all players, and the destination port SHALL be visible to the declaring player only under the normal fog-of-war rules.

#### Scenario: Hidden convoy
- **WHEN** any player fetches state while troops are in transit
- **THEN** no player sees the in-transit troops
