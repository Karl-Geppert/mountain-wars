## Purpose

Defines how matches are won and players eliminated.

## ADDED Requirements

### Requirement: Game mode (v1)
A match SHALL be configured with mode **Domination** at creation time. (Future TODO: `sudden_death` instant capital-capture-win variant.)

#### Scenario: Domination match
- **WHEN** a match is created
- **THEN** it runs in Domination mode with elimination-based victory and no instant win on capital capture

### Requirement: Capital capture (income denial)
Occupying an enemy player’s **designated capital** at resolution means that capital is captured (including if undefended). Capturing/occupying an enemy capital causes **income suspension** for that capital’s owner while it is enemy-held but does **not** make the hex the occupier’s designated capital unless a mutual swap occurs. Occupying multiple enemy capitals affects each owner’s income only. A reverted unfilled-slot hex is not a capital.

#### Scenario: Enemy capital captured and held
- **WHEN** a player’s troops occupy an enemy player’s designated capital at turn resolution
- **THEN** that enemy player’s capital is captured/held and their income is suspended while it remains enemy-held (game continues)

#### Scenario: Regain capital
- **WHEN** a player re-occupies their own designated capital or the occupying enemy vacates it so it is no longer enemy-held
- **THEN** income suspension for that capital is lifted subject to normal income rules

### Requirement: Mutual capital swap (2-player case)
If, in the **same turn** in a 2-player match, player A occupies B’s designated capital and player B occupies A’s designated capital at resolution (symmetric mutual capture), their designated capitals **trade allegiances** (each becomes the other’s new designated capital). The swap takes effect at the **end of step 2 (resolution)** and applies for **step 3 (income)** with **normal income rules** after swap. If only one side captures the other’s capital, no swap occurs. (Future TODO: multi-player/cycle mutual-swap rules.)

#### Scenario: Two-player mutual swap
- **WHEN** in a 2-player match A and B each occupy the other’s designated capital in the same turn resolution
- **THEN** their designated capitals swap at end of resolution, and income for that turn is evaluated under normal rules with the swapped capitals

#### Scenario: Non-mutual capture does not swap
- **WHEN** player A occupies player B’s designated capital but B does not occupy A’s designated capital in the same turn
- **THEN** no capital swap occurs and B’s designated capital remains B’s (held/captured by A as applicable)

### Requirement: Elimination
A player is eliminated when they have **0 troops at end of turn after income** (step 4 check). (A player with 0 troops before income may respawn if eligible for income, e.g. their designated capital is not enemy-held.) An eliminated player SHALL take no further turns.

#### Scenario: Eliminated after income
- **WHEN** a player has 0 troops at end of turn after income is applied
- **THEN** that player is eliminated and excluded from subsequent turns

#### Scenario: Respawn before elimination
- **WHEN** a player has 0 troops before income but is eligible for income at step 3
- **THEN** spawned troops are awarded and the player is not eliminated if they have > 0 troops at the end-of-turn check

### Requirement: Domination victory and draw
A player SHALL win when every other player has been eliminated (last standing). In 3–4 player matches, eliminated players are out while remaining players continue. If all remaining players are eliminated in the **same turn** (simultaneous total elimination/mutual annihilation), the match SHALL end in a **draw**.

#### Scenario: Last player standing
- **WHEN** all but one effective player have been eliminated
- **THEN** the remaining player is declared the winner and the match ends

#### Scenario: Mutual annihilation draw
- **WHEN** all remaining players are eliminated in the same turn
- **THEN** the match ends in a draw with no winner
