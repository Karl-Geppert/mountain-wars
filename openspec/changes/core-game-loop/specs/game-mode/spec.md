## Purpose

Defines how matches are won and players eliminated.

## ADDED Requirements

### Requirement: Selectable game modes
A match SHALL be configured as either Sudden Death or Domination at creation time.

#### Scenario: Mode selection
- **WHEN** a match is created with mode Sudden Death
- **THEN** the match ends immediately when any player captures an enemy capital

### Requirement: Sudden Death victory
In Sudden Death mode, a player SHALL win the match immediately upon capturing and occupying an enemy player's capital. A reverted unfilled-slot hex is not a capital.

#### Scenario: Capital capture ends the match
- **WHEN** a player's troops occupy an enemy player's capital at turn resolution in Sudden Death mode
- **THEN** that player is declared the winner and the match ends

### Requirement: Domination victory
In Domination mode, a player SHALL win when every other player has been eliminated; a player is eliminated when they control no troops and no hexes.

#### Scenario: Last player standing
- **WHEN** all but one player have zero troops and zero occupied hexes in Domination mode
- **THEN** the remaining player is declared the winner

### Requirement: Elimination on total loss
A player with no troops and no occupied hexes SHALL be eliminated and SHALL take no further turns.

#### Scenario: Eliminated player skipped
- **WHEN** a player is eliminated
- **THEN** subsequent turns exclude that player and their bot receives no further action windows

### Requirement: Draw on mutual annihilation
If every remaining player is eliminated in the same turn, the match SHALL end in a draw.

#### Scenario: Simultaneous wipe
- **WHEN** the final two players eliminate each other in the same turn resolution
- **THEN** the match ends with no winner
