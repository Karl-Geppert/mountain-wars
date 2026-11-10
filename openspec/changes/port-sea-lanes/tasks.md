## 1. Ports and water bodies

- [ ] 1.1 Add body-of-water identification (flood-fill water grouping) to the world generator and verify a generated map labels each water hex with a body id
- [ ] 1.2 Add port designation for city hexes adjacent to water, persisted in the world definition, and verify a round-trip through JSON preserves port flags and body ids

## 2. Crossing declaration and capacity

- [ ] 2.1 Implement crossing declaration (same body of water, destination friendly-or-empty) and verify invalid declarations are rejected with invalid-action errors
- [ ] 2.2 Implement boat capacity (5 troops per boat, configurable boats per port) and verify excess troops are rejected with a capacity error
- [ ] 2.3 Add the crossings/transit tables and migration, and verify the migration is idempotent

## 3. Transit and landing

- [ ] 3.1 Implement the transit state (off-map, invisible, non-combatant) with configurable duration (default 2 turns) and verify in-transit troops appear on no hex and cannot be attacked
- [ ] 3.2 Implement arrival resolution with destination re-check (occupy if friendly/empty, repelled return if enemy-occupied) and verify both paths with tests
- [ ] 3.3 Verify fog-of-war behavior: no player sees in-transit troops, and destination visibility follows the normal adjacency rules

## 4. API and war-room

- [ ] 4.1 Add the crossing endpoints to the OpenAPI document and verify Schemathesis contract tests pass
- [ ] 4.2 Show in-transit indicators in the war-room and verify the indicator appears while a crossing is underway

## 5. Tests

- [ ] 5.1 Add unit tests for declaration, capacity, transit, and landing rules and verify all pass via `pytest`
- [ ] 5.2 Add integration tests for a full crossing lifecycle (declare → transit → arrive/repel) and verify state transitions match the spec
- [ ] 5.3 Add a sea-lane strategy to one reference tournament bot and verify the e2e suite still completes with deterministic replay
