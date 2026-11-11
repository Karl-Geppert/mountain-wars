## Purpose

Renders live match state for spectators, refreshed each turn.

## ADDED Requirements

### Requirement: Per-turn refresh
The war-room SHALL display the current map state and SHALL refresh its view after each turn resolution (approximately every 30 seconds with default settings).

#### Scenario: Turn-by-turn updates
- **WHEN** a turn resolves
- **THEN** the war-room's next poll shows the new ownership and troop positions

### Requirement: God view for spectators
The war-room SHALL render the full match state (all players' territories and troops) regardless of any single player's fog-of-war visibility. Access to god-view map data SHALL require a privileged per-match spectator credential (separate from per-match bot credentials), obtainable per the match's spectator token policy (Policy A: creator-minted, retrievable lobby through match end). Spectator tokens are for observers only and MUST NOT be shared with active match participants or their bots.

#### Scenario: Spectator sees everything
- **WHEN** an authenticated spectator opens the war-room
- **THEN** all occupied hexes and troop counts are visible, including regions no single player can see

### Requirement: Viewport culling for huge maps
The war-room SHALL render only the hexes in the current viewport, aggregating detail at zoom levels so maps of 1M+ hexes remain renderable.

#### Scenario: Zoomed-out rendering
- **WHEN** a spectator views a 1M-hex map zoomed out
- **THEN** the viewer renders aggregated regions rather than individual hexes and fetches only the visible window from the server
