## 1. Property tests

- [ ] 1.1 Add Hypothesis generators for valid action sequences (moves, defends, retreats, looks) and verify generators only produce spec-valid actions
- [ ] 1.2 Implement the non-negative troops property and verify it holds over 1000 generated sequences
- [ ] 1.3 Implement the fog-of-war bound property and verify it holds over 1000 generated movement sequences
- [ ] 1.4 Implement the resolution-termination property and verify every generated turn resolves to a valid next state
- [ ] 1.5 Implement the seed-determinism property and verify replayed matches reproduce every turn result

## 2. Mutation gate

- [ ] 2.1 Integrate mutmut into the project and verify a full mutation run completes on the engine modules
- [ ] 2.2 Add the CI mutation stage with an 80% score gate and verify a build with a deliberately surviving mutation fails
- [ ] 2.3 Create the survivor justification allowlist and verify justified survivors pass while unjustified ones fail
- [ ] 2.4 Add mutation report archiving (score, survivors, per-module breakdown) and verify the CI artifact is produced

## 3. E2E tournaments

- [ ] 3.1 Implement the headless match runner driving bots over the real API and verify a full match completes to a declared winner
- [ ] 3.2 Implement three reference bot strategies (aggressive, expansionist, defensive) and verify each reaches combat, retreat, and look paths in a tournament
- [ ] 3.3 Implement seeded tournament replay and verify a replayed match produces identical turn-by-turn results

## 4. Drift detection

- [ ] 4.1 Add the OpenAPI diff stage against the previous release tag and verify a deliberately breaking field removal fails the check
- [ ] 4.2 Implement golden-master recording (seed + action transcript + turn results) and verify recordings can be regenerated with the documented command
- [ ] 4.3 Implement golden-master replay and verify a deliberately introduced resolution change fails with the first divergent turn reported
- [ ] 4.4 Add the drift report (contract differences, behavioral divergences) and verify the report is diagnosable for a simulated drift

## 5. CI integration

- [ ] 5.1 Wire property, mutation, tournament, and drift stages into CI in dependency order and verify the full pipeline runs green on a clean tree
- [ ] 5.2 Run the mutation gate and drift checks report-only for one release cycle, then flip to blocking, and verify the flip is recorded in CI configuration
