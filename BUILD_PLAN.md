# Mountain Wars — Build Plan

Incremental, testable build plan for `core-game-loop` (see `openspec/changes/core-game-loop/`). Goal: **avoid big-bang** by delivering a walking skeleton early, proving risk-heavy mechanics (determinism, bounds/windowing, authoritative dice) before layering complexity, and keeping every milestone behind an explicit test gate.

> Status: planning. Source specs/design/contract: `openspec/changes/core-game-loop/{proposal,design,tasks}.md`, `specs/`, `openapi.yaml`. Follow-on (later): `port-sea-lanes`, `test-hardening`.

## Principles
- **Vertical feedback early:** pure/deterministic logic and persistence first, then a runnable match loop, then full combat/economy, then contract/e2e/playable.
- **Always testable:** every milestone ends with automated checks (unit/integration/contract/e2e as appropriate) — no long stretch without a green gate.
- **Enforce invariants from the start:** `match_id` scoping everywhere, seeded determinism/RNG hooks, and windowed `(q,r)` access (never full-map load) from M2/M3 onward.
- **Contract-stabilized midstream:** lock OpenAPI/Schemathesis and multi-match isolation once core behavior exists (M7) before declaring playable (M8).

## Milestones

| # | Milestone | Scope (`tasks.md`) | Deliverable | Test gate (exit criteria) |
|---|---|---|---|---|
| M0 | **Scaffold & CI** | 1.1–1.2 | Python 3.12+/FastAPI project, config, structured logging; lint/type/test CI; app starts | Smoke test passes in CI (`pytest`); app boots |
| M1 | **World core (pure, deterministic)** | 2.1–2.6 | Axial hex model, hexagonal bounds `R`/OOB reject, adjacency; seeded terrain/water; capital/ford placement; reachability validation; JSON def + CLI & in-server path | Unit tests (neighbors/bounds/in-bounds predicate, OOB rejection), determinism (same seed+params → identical def), rejection cases, CLI→loadable file; no DB/server required |
| M2 | **Persistence & map I/O** | 3.1–3.5 | Postgres schema/migrations (worlds/matches/hexes/troops/intents/deltas/tenure/capitals, `match_id`), bulk load, windowed `(q,r)` queries (clipped to bounds), owned-hex counters, turn-delta persistence/resume | Migrations idempotent; 1M-hex synthetic load/query checks (window-only, no full-map load); counter consistency; restart/resume retains state/troops/tenure/capitals |
| M3 | **Match lifecycle & identity (walking skeleton)** | 14.1–14.6, 8.2–8.4, 4.1 (minimal) | Create/join/start (LOBBY→ACTIVE, partial-start 2b-revert), bot registration + per-match creds `(bot,match,slot)`, deterministic slots/roster, lifecycle/expiry; minimal `GET /matches`, `GET /state`, authz; initialize `starting_troops_per_player` & tenure | Integration: create→join→start yields correct initial state (bound capitals, troops, reverted slots); auth/cross-match/cross-player rejected; lobby/join/start/expiry rules enforced |
| M4 | **Turn engine & basic actions (no combat complexity)** | 4.1–4.6, 7.1–7.3, 8.1 (subset), 8.5 (basic) | Pipeline (window→resolve intents→income→win/advance), action intake/validation (per-troop, start-of-turn classification, merges/swaps, retreat/hold fallback, look/scout), fog/visibility & sliced state, pass/AFK/early resolve, seeded RNG/seed disclosure | Integration: full turn cycle on simple maps (move/merge/retreat/look/defend/pass), fog/forget/scout correctness, invalid intents/fallbacks, spawned troops not acting same turn, seed reproducibility |
| M5 | **Combat & dice protocol** | 5.1–5.13, 4.7, 8.1 (attacks/dice/assign) | Attack formation/ids, server dice, step-aware dice-state fetch, index-only injective assignment, pair resolution (+entrenchment, contested tie = no loss), outcomes, staged combat steps (contested entry pairwise sequential with per-pair both-side assignments; multi-attacker sub-resolutions vs evolved state), timeouts/forfeit per step, tenure updates, contest/step data model + windowed staged lifecycle | Unit tests per rule/path (tie/repel/occupied/contested/3-way/timeout/forfeit/entrenchment/reset) + integration: declare→dice→assign→resolve per step incl. deterministic order, evolving state, & no value-forgery |
| M6 | **Economy, capitals & victory** | 6.1–6.3, 3.4 (as needed) | Territory income at step 3 (post-swap), spawn at current designated capital, suspension/regain, 2p mutual swap, elimination (0 troops after income, respawn possible), domination win/draw, `capital_player_id` exposure | Tests for income counts/suspension/vacate/swap timing, capture non-win, respawn vs elimination, last-standing & mutual-annihilation draw (2–4p/partial rosters) |
| M7 | **API contract & limits hardening** | 8.1 (full), 8.2–8.5, rate/max-hex work, 14.7 | Full OpenAPI surface (incl. spectator token, replay/stats, window limits/rate limits per #8), consistent errors, `capital_player_id`/entrenched fields, multi-match isolation verified | **Schemathesis contract tests green**; authz/rate/429/400 cases; **two concurrent matches** e2e independent (14.7) |
| M8 | **Reference bot & end-to-end playability** | 10.1–10.2, 12.1–12.3 | Reference Python bot (state/actions/dice/assign within window) + opponent; plays complete matches; bot/player authoring guide (`docs/BOT_AUTHORING.md`) with example client flow | **E2E: full match to completion** (deterministic, exercises move/attack/defend/retreat/look, income/capture/swap/victory); unit+contract+integration suites green (12.1–12.3). E2E also validates bot-building instructions (a client built from the guide can play). *First “playable” milestone* |
| M9 | **War-room & spectator** | 9.1–9.2, spectator flow | Web viewer (canvas/SVG), window polling (>=30s), viewport culling/tiling/aggregation within 25k-hex limit, god view via spectator token/Policy A | Manual/automated checks: updates per turn, 1M-hex zoomed-out via aggregated/tiled compliant windows; spectator auth/rate enforced |
| M10 | **Observability & ops readiness** | 11.1–11.8, 13.1–13.3 | Metrics/SLOs/alerts, correlated logs, replay & bot-stats endpoints (public), FreeBSD rc.d, backups/DDNS/hardening, uptime alerts; observability/operations playbook (`docs/OBSERVABILITY.md`) | Metrics/alert/log-correlation tests; replay determinism & stats correctness; restart/backup-restore/alert checks; playbook documents what is shown where and runbooks |

## Milestone checklist

- [x] **M0** Scaffold & CI
- [x] **M1** World core (pure, deterministic)
- [x] **M2** Persistence & map I/O
- [ ] **M3** Match lifecycle & identity (walking skeleton)
- [ ] **M4** Turn engine & basic actions
- [ ] **M5** Combat & dice protocol
- [ ] **M6** Economy, capitals & victory
- [ ] **M7** API contract & limits hardening
- [ ] **M8** Reference bot & end-to-end playability *(playable)*
- [ ] **M9** War-room & spectator
- [ ] **M10** Observability & ops readiness

## Testing cadence by milestone

Testing is **staged per spec** but introduced **incrementally** (not big-bang): bake fast/local checks into each milestone, and promote heavy gates in `test-hardening` once behavior/contracts stabilize.

- **`core-game-loop` (change 1):** unit, integration, and contract (OpenAPI/Schemathesis) in CI.
- **`test-hardening` (change 2):** property (Hypothesis), mutation gate (mutmut ≥80%), e2e bot tournaments, drift detection (OpenAPI diff + golden-master replay). Run mutation/drift report-only before blocking, per its plan.

| Test type | When to introduce | Notes |
|---|---|---|
| **Unit** | **M0+ (every milestone)** | Co-develop with code; gate each milestone. High value for pure logic (M1 world/bounds, M5 combat). |
| **Integration** | **M2+** (DB), **M3+** (API/turn flow) | Add per capability as it lands (lifecycle, turn cycle, persistence/resume, multi-match). Full turn-cycle gate at M8 (12.3). |
| **Contract (Schemathesis)** | **M3/M4 incremental, gate M7** | Validate endpoints as they appear; full OpenAPI contract green at M7 and kept green. |
| **Determinism / seed & golden-seed checks** | **M1, M4, M5, M8** | Same seed+inputs ⇒ same world/rolls/resolution/replay. Assert in generator (M1), RNG/turns (M4), dice/combat (M5), e2e+replay (M8); foundation for golden-master drift. |
| **Property-based (Hypothesis)** | **Start M1, expand M4–M6, formalize in `test-hardening`** | M1: generator/bounds/reachability invariants. M4–M6: state/turn/combat/economy invariants (non-negative troops, fog bounds, termination, determinism). Grow with modules; comprehensive battery/gate in hardening. |
| **Metamorphic** | **Alongside property tests (M1, M4–M6+)** | Relations where oracles are hard: seed⇒identical output, axial math/bounds invariances, resolution consistency under equivalent inputs/seeded replay, invariant preservation under controlled changes. Implement as Hypothesis strategies/relations. |
| **Mutation (mutmut)** | **Report-only from M4–M5, enforce ≥80% in `test-hardening`** | Measure per stabilized module early to strengthen tests; avoid blocking gate while rules move. Flip to blocking after report-only cycle once core stabilizes. |
| **E2E bot match (smoke)** | **M8** | Single complete deterministic match (reference bot) as playable gate. |
| **E2E bot tournaments** | **`test-hardening` (post-M8)** | Multi-strategy, seeded tournament matrix on stable rules. |
| **Drift detection (OpenAPI diff + golden-master replay)** | **`test-hardening` (post-M8)** | Requires baseline contract + recorded golden replays from deterministic e2e (M7/M8 artifacts). |

**Rule of thumb:** per milestone, add unit/integration (+ contract where relevant) for what shipped, and property/metamorphic/determinism invariants for pure or rule-heavy logic while fresh; reserve enforced mutation/tournament/drift gates for the hardening phase on stable behavior.

## Notes & dependencies
- **M8** is the first fully playable end-to-end gate; do not treat earlier milestones as “done-done” for gameplay until M8 passes. E2E should exercise play by creating multiple bot clients (and validates the bot-authoring instructions/guide).
- **Documentation is a first-class deliverable:** keep `docs/BOT_AUTHORING.md` (game mechanics, API/protocol, how to build a player client) and `docs/OBSERVABILITY.md` (runtime playbooks: what is shown where for metrics/logs/alerts/replay/stats) current as capabilities land (draft early, finalize/validate at M8/M10).
- Some work parallelizes within a milestone (e.g. pure rules vs API wiring) but merges only behind that milestone’s test gate.
- `match_id` scoping, seeded determinism/RNG hooks, and windowed/no-full-map access are cross-cutting — enforce continuously from M2/M3.
- **Follow-on changes (after core playable):** `openspec/changes/port-sea-lanes/` (sea lanes/ports/transit) and `openspec/changes/test-hardening/` (property/mutation/e2e tournaments/drift).
- Keep `openspec/changes/core-game-loop/tasks.md` as the detailed task source of truth; this plan groups those tasks into deliverable/testable increments.
