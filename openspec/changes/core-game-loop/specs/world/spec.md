## Purpose

Defines the hex-grid world model that all game mechanics operate on.

## ADDED Requirements

### Requirement: Hex grid with axial coordinates
The world SHALL be a hex grid addressed by axial coordinates (q, r). Each hex SHALL have exactly one terrain type from: land, water, or city.

#### Scenario: Grid addressing
- **WHEN** a world of a given size is created
- **THEN** every hex is addressable by a unique (q, r) pair and every coordinate within the grid maps to exactly one hex

### Requirement: Map bounds and shape
The valid map SHALL be a **hexagonal region of radius R** centered at `(0,0)`, where `size = R` (the map radius). A coordinate `(q, r)` is in-bounds iff `max(|q|, |r|, |q+r|) <= R`; all other coordinates are outside the map and are not valid hexes.

#### Scenario: In-bounds predicate
- **WHEN** a world is created with size (radius) R
- **THEN** exactly the hexes satisfying `max(|q|, |r|, |q+r|) <= R` exist in the map (total `3R(R+1)+1`), centered at `(0,0)`

#### Scenario: Out-of-bounds coordinates rejected
- **WHEN** an action, request, or target references a coordinate outside the map bounds
- **THEN** the server rejects it as invalid (e.g. `invalid_action` or `bad_request`)

### Requirement: Coordinate-computable adjacency
The six neighbors of a hex SHALL be computable from its axial coordinates alone, without stored edge data.

#### Scenario: Neighbor lookup
- **WHEN** the neighbors of hex (q, r) are requested
- **THEN** the system returns the six axial neighbor coordinates, filtering out any that fall outside the grid/map bounds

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

### Requirement: Non-capital city terrain (v1)
A hex with `city` terrain that is **not** a current designated capital SHALL have **no special gameplay effect in v1**. It is passable/occupiable territory treated as ordinary land for movement, combat, visibility, and territory income (not a water hex). “Capital” effects apply only to hexes designated by `capital_player_id`, independent of underlying terrain.

#### Scenario: Non-capital city behaves as ordinary territory
- **WHEN** a non-capital `city` hex (including a reverted unfilled-slot former capital) is occupied or traversed
- **THEN** it follows the same rules as land terrain for movement, combat, fog-of-war, and territory income, with no additional bonus or penalty
