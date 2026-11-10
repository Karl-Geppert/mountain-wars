## Context

Change 1 (core-game-loop) delivers the engine with unit, contract, and integration tests plus the determinism hooks (per-turn seeded RNG, integer math, post-turn seed disclosure) that make advanced verification possible. This change layers the hardening battery on top; it adds no runtime behavior.

## Goals / Non-Goals

**Goals:**
- Prove invariants over arbitrary inputs (property tests)
- Prove the test suite catches faults (mutation gate ≥80%)
- Prove the stack works end-to-end under varied strategies (tournaments)
- Catch contract and behavioral drift before release (OpenAPI diff, golden-master replay)

**Non-Goals:**
- Changing game mechanics or API surface
- Performance/load testing (deferred; revisit at scale testing)
- Fuzzing the HTTP layer beyond Schemathesis contract tests (deferred)

## Decisions

**1. Hypothesis for property tests.** Best-in-class Python property testing; integrates with pytest; generators can model arbitrary valid action sequences over the engine's pure functions. Alternative: quickcheck-style hand-rolled generators — rejected, more code for less coverage.

**2. mutmut with an 80% gate.** mutmut is the mature Python mutation tool; 80% balances signal vs noise (some mutations are equivalent or trivial). Survivors must be killed or justified in a checked-in allowlist. Alternative: no gate (report only) — rejected, a gate is what makes the score meaningful.

**3. Headless tournaments over the real API.** Bots run as separate processes against the live server, exactly like external bot authors would — this tests the actual contract, not internal functions. Alternative: in-process matches — rejected, it would bypass the API and miss contract regressions.

**4. Golden-master replay for behavioral drift.** Recorded matches (seed + action transcripts + turn results) are replayed against the current build; any divergence fails the build. Determinism (change 1) makes this cheap and exact. Alternative: snapshot testing of state JSON — rejected, more brittle and larger fixtures.

**5. OpenAPI diff for contract drift.** Diff the published document against the previous release tag; breaking changes fail unless annotated as intentional in the PR. Alternative: versioned URLs (/v2/) — deferred; v1 has no clients to break yet, but the diff still catches accidental drift.

**6. Fixtures committed to the repo.** Golden-master recordings and tournament seeds live in-repo so drift checks run on every CI build without external state.

## Risks / Trade-offs

- [Property tests can be slow on huge state spaces] → Mitigation: bound generated map sizes and turn counts; keep the suite under the CI time budget
- [Mutation testing is CPU-heavy] → Mitigation: run mutmut on a subset of engine modules per build and the full set nightly
- [Golden masters go stale when intentional behavior changes] → Mitigation: recordings are regenerated deliberately via a documented command, with the diff reviewed in the PR
- [False confidence from bots that all play similarly] → Mitigation: require three distinct strategies and monitor path coverage

## Migration Plan

No deployment migration. CI gains stages; the mutation gate and drift checks start as report-only for one release cycle, then flip to blocking once baselines are established.

## Open Questions

- Exact nightly vs per-build split for the full mutation run (proposed: engine modules per build, full set nightly)
- Whether golden-master fixtures should include the war-room render output (proposed: no, API responses only)
