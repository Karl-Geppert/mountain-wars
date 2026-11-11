## Purpose

Governs troop income and spawning so territory translates into reinforcements.

## ADDED Requirements

### Requirement: Territory income
During the **Income** step of each turn's resolution pipeline (after intent resolution and ownership updates, before win check/advance) a player SHALL receive one troop for every 3 hexes they occupy by default (configurable ratio), computed from the player's owned-hex counter. Troops awarded as income SHALL NOT act until the next turn.

#### Scenario: Income scales with territory
- **WHEN** a player occupies 7 hexes when income is awarded for a turn with the default ratio
- **THEN** the player receives 2 new troops (available to act in the following turn)

### Requirement: Capital spawning
New troops SHALL spawn at the player's current designated capital hex.

#### Scenario: Reinforcements at capital
- **WHEN** income is awarded
- **THEN** the new troops are added to the stack at the player's current designated capital

### Requirement: Enemy-capital suspension
A player whose current designated capital is occupied by enemy troops SHALL receive no income for that turn. Suspension is evaluated at the income step (step 3) against post-resolution state (including any 2-player mutual capital swap applied at end of step 2). Suspension lifts when the player re-occupies their designated capital or when occupying enemies vacate it (capital no longer enemy-held).

#### Scenario: No income while capital held
- **WHEN** an enemy occupies a player's designated capital when income is evaluated
- **THEN** the player receives zero troops that turn

#### Scenario: Income restored when capital vacated
- **WHEN** occupying enemy troops vacate a player's designated capital so it is no longer enemy-held at income evaluation
- **THEN** the player is eligible for income under normal rules

#### Scenario: Income after mutual swap (2-player)
- **WHEN** a 2-player mutual capital swap occurs at end of resolution and each player occupies their new designated capital at income evaluation
- **THEN** income is evaluated under normal rules after swap (not automatically suspended by the pre-swap capture)

### Requirement: Non-negative troops
The system SHALL never allow a player's troop count on any hex or in total to become negative.

#### Scenario: Combat never overdraws
- **WHEN** combat resolves losses for a side
- **THEN** the side's troop count is reduced by at most the number of troops present
