## Context

Core engine and persistence ship in change 1; this change adds a naval layer. The agreed v2 mechanics: ports on bodies of water, multi-turn transit with troops off-map, 5 troops per boat, configurable boats per port, and repelled landings when the destination is seized. The design must fit the existing action/turn model (per-troop actions, 30s windows, server-authoritative resolution) and the fog-of-war rules.

## Goals / Non-Goals

**Goals:**
- Sea-lane crossings as a natural extension of movement, reusing the action/turn machinery
- Bounded capacity per port so convoys are a strategic resource
- Safe landing rules that handle a seized destination

**Non-Goals:**
- Naval combat between convoys (deferred)
- Boats as separate entities with their own state beyond per-port capacity counts (deferred)
- Changing how fords work (unchanged from change 1)

## Decisions

**1. Transit is a first-class state, not a hex.** In-transit troops occupy no hex, are invisible, and cannot fight. This keeps the combat and fog-of-war engines untouched — transit is simply an exclusion from map state until arrival. Alternative: model convoys on water hexes — rejected, it would require water occupation rules and complicate fog-of-war.

**2. Crossing is a per-troop-group action declared like a move.** A player nominates which troops at the port depart; the crossing occupies those troops' action for the turn of departure. Arrival is processed by the server at turn resolution, so no player input is needed at landing — mirroring how defenders need no input in combat.

**3. Capacity is per-port, per-body-of-water.** Each port supports a configurable boat count; each boat carries 5 troops. Capacity is checked at declaration against currently in-transit totals, transactionally with the declaration write.

**4. Seized destination → repelled return.** The destination is re-checked at arrival (not declaration): friendly or empty → occupy; enemy-occupied → return to origin. This avoids mid-transit combat and keeps resolution deterministic. Alternative: mid-transit combat with the seizer — rejected, adds a whole combat mode for little v2 value.

**5. Transit duration is a match parameter (default 2 turns).** Keeps balance tunable without code changes.

**6. Ports are designated at world generation.** The generator flags port cities per body of water; the designation is part of the world definition, so it is persistent, reproducible, and replayable.

## Risks / Trade-offs

- [Transit troops are invulnerable, enabling "turtling" across water] → Mitigation: transit takes 2+ turns and capacity is limited; naval combat is the natural future counter
- [Destination-state re-check adds a race with simultaneous turns] → Mitigation: all resolution is simultaneous and server-side; the arrival check happens in the same transaction as turn resolution
- [Port capacity could be confused with hex stacking limits] → Mitigation: capacity applies only to in-transit totals, documented in the API and war-room
- [Bodies of water must be identified at generation time] → Mitigation: flood-fill water grouping during world generation, persisted with the world definition

## Migration Plan

Additive schema change: new ports column/table and a crossings table, applied by an idempotent migration at service start. Existing matches are unaffected (no ports in old world definitions); new matches may include ports when the generator is configured to do so.

## Open Questions

- Whether a port's boat count should be upgradeable during a match (proposed: fixed per world definition for v2)
- Whether repelled troops consume the origin port's capacity again on return (proposed: no — they simply rejoin the stack)
