## MODIFIED Requirements

### Requirement: Territory income
During the **Income** step of each turn's resolution pipeline (after intent resolution and ownership updates, before win check/advance) a player whose current designated capital is not enemy-held SHALL receive **base capital income of 1 troop** plus **1 troop for every 3 hexes they occupy** by default (configurable ratio), computed from the player's owned-hex counter. Total eligible income is `1 + floor(owned_hexes / 3)`. Troops awarded as income SHALL NOT act until the next turn.

#### Scenario: Base income with minimal territory
- **WHEN** a player owns 1 hex and their designated capital is not enemy-held at income evaluation
- **THEN** the player receives 1 troop (base capital income), available to act in the following turn

#### Scenario: Income scales with territory
- **WHEN** a player occupies 7 hexes and their designated capital is not enemy-held at income evaluation with the default ratio
- **THEN** the player receives 3 new troops (`1 base + 2 territory`), available to act in the following turn

### Requirement: Enemy-capital suspension
A player whose current designated capital is occupied by enemy troops SHALL receive no income for that turn, including base capital income and territory income. Suspension is evaluated at the income step (step 3) against post-resolution state (including any 2-player mutual capital swap applied at end of step 2). Suspension lifts when the player re-occupies their designated capital or when occupying enemies vacate it (capital no longer enemy-held).

#### Scenario: No income while capital held
- **WHEN** an enemy occupies a player's designated capital when income is evaluated
- **THEN** the player receives zero troops that turn, including no base capital income

#### Scenario: Income restored when capital vacated
- **WHEN** occupying enemy troops vacate a player's designated capital so it is no longer enemy-held at income evaluation
- **THEN** the player is eligible for income under normal rules, including base capital income

#### Scenario: Income after mutual swap (2-player)
- **WHEN** a 2-player mutual capital swap occurs at end of resolution and each player occupies their new designated capital at income evaluation
- **THEN** income is evaluated under normal rules after swap (not automatically suspended by the pre-swap capture)