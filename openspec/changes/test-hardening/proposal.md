## Why

The core game loop (change 1) ships with unit, contract, and integration tests, but that alone cannot prove the engine is robust: invariants can silently break on unusual inputs, tests can pass while missing whole fault classes, and refactors can drift behavior without any test failing. The north star — robust, secure, reliable, quick — requires a hardened test battery.

## What Changes

- Property-based tests (Hypothesis) over the game invariants: non-negative troops, fog-of-war never exceeds adjacency, resolution terminates, determinism from seed
- Mutation testing gate (mutmut) with a minimum 80% mutation score in CI; surviving mutations block merge
- End-to-end bot tournaments: headless full matches between reference bots with different strategies, replayable from seeds
- Drift detection: OpenAPI diff in CI to catch contract drift, plus golden-master replay of recorded games to catch behavioral drift

## Capabilities

### New Capabilities
- `testing/property-tests`: property-based verification of game invariants over arbitrary inputs
- `testing/mutation-gate`: mutation testing that proves the test battery catches faults, with a CI score gate
- `testing/e2e-tournaments`: headless end-to-end matches between reference bots, replayable from seeds
- `testing/drift-detection`: detection of API contract drift (OpenAPI diff) and behavioral drift (golden-master replay)

### Modified Capabilities
<!-- No existing capabilities change behavior; the core-game-loop specs remain as written. -->

## Impact

- CI pipeline gains property, mutation, e2e, and drift stages; merge gates get stricter
- New dev dependencies: hypothesis, mutmut, schemathesis (already used), openapi-diff tooling
- Recorded golden-master game fixtures committed to the repo
- No runtime code changes required beyond what change 1 provides (determinism hooks already specced)
