## Why

Water separates landmasses, and v1 fords are single-file bottlenecks. Sea-lane crossings between port cities give troops a second way to cross water — faster-moving convoys with capacity limits — adding a strategic naval dimension. This is the second-tier feature agreed for change 3; it builds on the core engine and persistence layer from change 1.

## What Changes

- Port designation: a city hex adjacent to water can be designated a port on a body of water
- Sea-lane crossings: from a port occupied by your troops to another port on the same body of water that is friendly-occupied or empty
- Transit state: a crossing takes a configurable number of turns; in-transit troops are off the map (occupying no hex, immune to combat)
- Capacity: 5 troops per boat, up to the number of boats the departure port supports (configurable)
- Landing: on arrival, troops occupy the destination if it is still friendly or empty; if it became enemy-occupied, the landing is repelled and troops return to the origin port

## Capabilities

### New Capabilities
- `sea-lanes`: port designation, crossing declaration, multi-turn transit, boat capacity, and landing resolution

### Modified Capabilities
<!-- No existing requirement changes; sea-lanes extend movement options without altering the core action rules. -->

## Impact

- New engine module (transit state machine, capacity tracking) and one new API endpoint family for crossings
- Postgres gains a crossings/transit table
- War-room gains an in-transit indicator
- New unit and integration tests; e2e tournament bots may adopt sea-lane strategies
