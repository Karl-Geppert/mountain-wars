## Purpose

Produces seeded, validated world definitions used to start matches.

## ADDED Requirements

### Requirement: Seeded deterministic generation
The generator SHALL accept a seed and SHALL produce identical world definitions for the same seed and parameters.

#### Scenario: Reproducible favorite map
- **WHEN** the generator is run twice with the same seed, size, water ratio, and player count
- **THEN** both runs produce identical world definitions

### Requirement: Configurable generation parameters
The generator SHALL accept map size, water ratio (default approximately 25 percent), and player count as parameters. Map `size` SHALL be the hexagonal map radius `R` (centered at `(0,0)`), defining the in-bounds region `max(|q|, |r|, |q+r|) <= R`.

#### Scenario: Parameterized generation
- **WHEN** a world is generated with size R and water ratio W
- **THEN** the resulting grid is the hexagonal region of radius R centered at `(0,0)` and approximately W percent of its hexes are water

### Requirement: Capital placement constraints
The generator SHALL designate one city as a capital per player slot for the match's player_count (v1: 2-4), placed on land, with pairwise capital separation of at least 25 percent and at most 75 percent of the map radius by default, both configurable. The map radius is `R` (the map size) measured from the center `(0,0)`. Each designated capital is associated with a slot; if a slot is unfilled at game start, that capital reverts per the initial match state rules.

#### Scenario: Capitals neither too close nor too far
- **WHEN** a world is generated for 2-4 player slots
- **THEN** every pair of designated capitals is separated by at least the configured minimum distance and no pair exceeds the configured maximum distance, and all capitals/placed content lie within map bounds

### Requirement: Ford placement
Where water separates landmasses, the generator may place fords; each ford SHALL be a single water hex flagged crossable and adjacent to land on opposite sides.

#### Scenario: Ford connectivity
- **WHEN** a ford is placed between two landmasses
- **THEN** the ford hex is adjacent to at least one land hex on each of two opposite sides and is exactly one hex wide

### Requirement: Reachability validation
The generator SHALL reject any world in which at least one capital is not reachable from every other capital via land and ford hexes.

#### Scenario: Isolated capital rejected
- **WHEN** a generated world would leave a capital unreachable from another capital
- **THEN** the generator rejects the world and reports the unreachable capitals

### Requirement: Definition output and in-server fallback
The generator SHALL emit world definitions as JSON documents via a standalone CLI and via an in-server code path, suitable for bulk loading into persistence at match start.

#### Scenario: CLI definition file
- **WHEN** the generator CLI runs with a seed and parameters
- **THEN** it writes a JSON world definition to a file that the server can load when starting a match
