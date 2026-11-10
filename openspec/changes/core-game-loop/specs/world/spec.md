## Purpose

Defines the hex-grid world model that all game mechanics operate on.

## ADDED Requirements

### Requirement: Hex grid with axial coordinates
The world SHALL be a hex grid addressed by axial coordinates (q, r). Each hex SHALL have exactly one terrain type from: land, water, or city.

#### Scenario: Grid addressing
- **WHEN** a world of a given size is created
- **THEN** every hex is addressable by a unique (q, r) pair and every coordinate within the grid maps to exactly one hex

### Requirement: Coordinate-computable adjacency
The six neighbors of a hex SHALL be computable from its axial coordinates alone, without stored edge data.

#### Scenario: Neighbor lookup
- **WHEN** the neighbors of hex (q, r) are requested
- **THEN** the system returns the six axial neighbor coordinates, filtering out any that fall outside the grid

### Requirement: Ford crossing hexes
A water hex MAY be flagged as crossable (a ford). A ford SHALL be one hex wide, SHALL be adjacent to land on at least one hex on each of two opposite sides, and SHALL behave as passable terrain for movement.

#### Scenario: Ford traversal
- **WHEN** a troop moves into a ford hex from one adjacent land hex
- **THEN** the troop occupies the ford hex and MAY move out to the land hex on the opposite side on a later turn at the normal move rate

### Requirement: Water and ford hexes carry no territorial value
Water hexes (including fords) SHALL NOT count toward territory income and SHALL NOT be valid locations for cities or capitals.

#### Scenario: Income excludes water
- **WHEN** income is calculated for a player occupying only land hexes and a ford
- **THEN** only the land hexes count toward the troop total
