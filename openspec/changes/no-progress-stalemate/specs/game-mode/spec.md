## MODIFIED Requirements

### Requirement: Domination victory and draw
A player SHALL win when every other player has been eliminated (last standing). In 3-4 player matches, eliminated players are out while remaining players continue. If all remaining players are eliminated in the **same turn** (simultaneous total elimination/mutual annihilation), the match SHALL end in a **draw**. If a match reaches the configured no-progress threshold while still ACTIVE, the server SHALL evaluate a deterministic tiebreaker among players with >=1 alive troop on the board after income: (1) most owned hexes, (2) most alive troops, (3) most designated capitals currently occupied by that player (including capitals of active or eliminated players), (4) most other players wiped out as credited eliminations, (5) draw if still tied. The match result SHALL record a no-progress end reason when ended by this tiebreaker.

#### Scenario: Last player standing
- **WHEN** all but one effective player have been eliminated
- **THEN** the remaining player is declared the winner and the match ends

#### Scenario: Mutual annihilation draw
- **WHEN** all remaining players are eliminated in the same turn
- **THEN** the match ends in a draw with no winner

#### Scenario: No-progress tiebreaker by owned hexes
- **WHEN** no-progress threshold is reached and one remaining player owns more hexes than all other remaining players
- **THEN** that player wins with a no-progress tiebreaker end reason

#### Scenario: No-progress tiebreaker by alive troops
- **WHEN** owned hexes are tied among top remaining players and one has more alive troops
- **THEN** that player wins with a no-progress tiebreaker end reason

#### Scenario: No-progress tiebreaker by occupied capitals
- **WHEN** owned hexes and alive troops are tied among top remaining players and one occupies more designated capitals (active or eliminated players)
- **THEN** that player wins with a no-progress tiebreaker end reason

#### Scenario: No-progress tiebreaker by credited eliminations
- **WHEN** levels 1-3 are tied among top remaining players and one has more credited opponent eliminations
- **THEN** that player wins with a no-progress tiebreaker end reason

#### Scenario: No-progress tiebreaker fully tied
- **WHEN** levels 1-4 are tied among top remaining players
- **THEN** the match ends in a draw with a no-progress tiebreaker end reason

### Requirement: Elimination
A player is eliminated when they have **0 troops at end of turn after income** (step 4 check). (A player with 0 troops before income may respawn if eligible for income, e.g. their designated capital is not enemy-held.) An eliminated player SHALL take no further turns. When a player is eliminated, the system SHALL record deterministic elimination credit (`eliminated_by_slot`) when attribution is clear; otherwise it SHALL record NULL.

#### Scenario: Eliminated after income
- **WHEN** a player has 0 troops at end of turn after income is applied
- **THEN** that player is eliminated and excluded from subsequent turns

#### Scenario: Respawn before elimination
- **WHEN** a player has 0 troops before income but is eligible for income at step 3
- **THEN** spawned troops are awarded and the player is not eliminated if they have > 0 troops at the end-of-turn check

#### Scenario: Elimination credit recorded
- **WHEN** a player is eliminated and a deterministic eliminating opponent can be attributed
- **THEN** the eliminated player's record stores `eliminated_by_slot` for that opponent