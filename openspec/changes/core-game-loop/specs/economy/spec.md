## Purpose

Governs troop income and spawning so territory translates into reinforcements.

## ADDED Requirements

### Requirement: Territory income
During the **Income** step of each turn's resolution pipeline (after intent resolution and ownership updates, before win check/advance) a player SHALL receive one troop for every 3 hexes they occupy by default (configurable ratio), computed from the player's owned-hex counter. Troops awarded as income SHALL NOT act until the next turn.

#### Scenario: Income scales with territory
- **WHEN** a player occupies 7 hexes when income is awarded for a turn with the default ratio
- **THEN** the player receives 2 new troops (available to act in the following turn)

### Requirement: Capital spawning
New troops SHALL spawn at the player's capital hex.

#### Scenario: Reinforcements at capital
- **WHEN** income is awarded
- **THEN** the new troops are added to the stack at the player's capital

### Requirement: Enemy-capital suspension
A player whose capital is occupied by enemy troops SHALL receive no income for that turn.

#### Scenario: No income while capital held
- **WHEN** an enemy holds a player's capital at the start of that player's income phase
- **THEN** the player receives zero troops that turn

### Requirement: Non-negative troops
The system SHALL never allow a player's troop count on any hex or in total to become negative.

#### Scenario: Combat never overdraws
- **WHEN** combat resolves losses for a side
- **THEN** the side's troop count is reduced by at most the number of troops present
