## Purpose

Property-based tests that prove game invariants hold for arbitrary inputs.

## ADDED Requirements

### Requirement: Non-negative troops invariant
Property tests SHALL verify that for any sequence of valid actions and resolutions, no player's troop count on any hex or in total ever becomes negative.

#### Scenario: Arbitrary combat sequences
- **WHEN** the property test generates random valid attack and assignment sequences
- **THEN** troop counts remain non-negative after every resolution

### Requirement: Fog-of-war bound invariant
Property tests SHALL verify that a player's visible set never contains a hex that is not occupied by or adjacent to one of the player's troops.

#### Scenario: Arbitrary movement sequences
- **WHEN** the property test generates random valid movement sequences
- **THEN** every hex reported as visible satisfies the adjacency rule

### Requirement: Resolution termination
Property tests SHALL verify that turn resolution always terminates and produces a valid next turn state for any valid action set.

#### Scenario: Arbitrary action sets
- **WHEN** the property test generates random valid per-troop action sets within a turn window
- **THEN** resolution completes and yields a consistent next-turn state

### Requirement: Seed determinism invariant
Property tests SHALL verify that replaying any match from its initial seed reproduces the exact sequence of turn results.

#### Scenario: Seeded replay equality
- **WHEN** a generated match is replayed from the same initial seed
- **THEN** every turn result, including all dice values, is identical to the original
