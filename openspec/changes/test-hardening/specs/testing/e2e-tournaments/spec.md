## Purpose

End-to-end matches between reference bots that prove the whole stack works as a system.

## ADDED Requirements

### Requirement: Headless match runner
The system SHALL provide a headless runner that plays complete matches between bots over the real API without human interaction.

#### Scenario: Full match to completion
- **WHEN** the runner starts a match between two reference bots
- **THEN** the match runs to a declared winner via the same endpoints external bots use

### Requirement: Strategy-varied reference bots
The e2e suite SHALL include reference bots with meaningfully different strategies (e.g., aggressive, expansionist, defensive) so different code paths are exercised.

#### Scenario: Diverse strategy coverage
- **WHEN** the e2e suite runs
- **THEN** at least three distinct bot strategies compete and each reaches combat, retreat, and look paths during the tournament

### Requirement: Seeded replayability
Every e2e match SHALL be runnable from a recorded seed and SHALL reproduce the same result on replay.

#### Scenario: Tournament replay
- **WHEN** an e2e match is replayed from its recorded seed
- **THEN** the match outcome and turn-by-turn results are identical
