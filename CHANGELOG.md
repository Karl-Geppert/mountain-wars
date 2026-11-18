# Changelog / Build Log

Project progress is tracked incrementally by milestone (see `BUILD_PLAN.md`). This log records implemented milestones, notable changes, and verification notes.

## [Unreleased]

### M8 — per-bot authorization verified (task 8.2) and rate-limit test made deterministic
**Scope:** cross-troop/cross-match authorization; deterministic token-bucket tests

- **Authorization (8.2):** new HTTP test — player A's credential submitting an action on player B's troop is rejected (`invalid_action`, nothing persisted for the enemy troop), and match 1's token against match 2's endpoint is rejected with `403 cross_match_credential` while match 2's own token works (cross-match credential rejection was already covered at service level in the M3 suite).
- **Deterministic rate-limit tests:** the previous burst loop could miss `429` when request latency exceeded the replenishment interval (bucket refills as fast as it drains). The token-bucket math is now unit-tested directly (defaults 10 req/s / burst 20, burst exhaustion, per-credential buckets, refill after sleep with margin), and the HTTP wiring test pins replenishment to zero via `monkeypatch` so exactly 20 requests pass and the 21st returns `429 rate_limit` deterministically.
- **Tests:** full suite 73 passed; ruff/mypy clean.

### M7 — fog of war completed (tasks 7.1–7.3)
**Scope:** adjacency visibility with forget-on-loss, sliced state, look-based scouting

- **Adjacency visibility with forget-on-loss (7.1):** player state computes visibility fresh each call — own troop hexes plus in-bounds neighbors. New test walks a troop out one hex and back: the hex one step beyond becomes visible while occupied and disappears from state once no friendly troop is adjacent (no stale-hex memory).
- **Sliced state responses (7.2):** state carries only the caller's own troops (with `troop_ids`) and visible hexes; unseen hexes are absent entirely, and enemy occupants of visible hexes report `player_id` + `count` without troop ids. New API test stages one enemy troop far outside visibility (absent) and two adjacent (visible as a bare count), and asserts no visible hex ever discloses enemy `troop_ids`.
- **Look-based scouting (7.3):** a `look` action this turn extends visibility to distance 2 from the scouting troop for the remainder of the turn; new test shows a distance-2 hex appear during the look turn, a distance-3 hex stay hidden, and vision reverting to the adjacency rule once the turn advances.
- **Tests:** new `tests/test_db_fog_m7.py` (7.1, 7.3), `tests/test_api_http_db.py` gains the 7.2 sliced-state test. Full suite: 71 passed; ruff/mypy clean.

### M6 — economy and victory completed (tasks 6.1–6.3, 8.5)
**Scope:** income, capital suspension/swap, domination victory/draw; combat reconcile fix

- **Income (6.1):** `owned_hexes // 3` troops spawn at the current designated capital during the income step (after intent resolution, ownership reconciliation, and any 2p mutual capital swap); enemy presence at the capital suspends income. New tests: capture→hold→regain arc (real staged combat with forced dice — captured capital yields zero income while held, regained capital resumes it; match stays ACTIVE throughout, ownership/counters flip with each capture), suspension lifted when the occupier vacates, and 2p mutual capital swap (designated capitals exchange, income spawns at the NEW capitals, `capital_swap_2p` recorded in the turn delta effects) plus non-mutual occupation leaving capitals unchanged.
- **Victory/draw (6.2/6.3):** already-implemented paths verified by existing tests — capital capture is income denial (not instant win), post-income elimination, respawn before elimination, last-player-standing win, and simultaneous-elimination draw.
- **Combat reconcile fix (M5/M6 interface):** combat steps resolved mid-window via assignment submission never flowed through the window-close loop, so captured hexes' ownership/counters/entrenchment tenure were never reconciled. `resolve_pending_contests_for_turn` now seeds its affected hexes with every contest target and committed-troop origin of the turn (idempotent), so mid-window captures flip `hex_state` ownership immediately at resolution.
- **Audit tick (8.5):** attack units from move actions with server-assigned attack_ids, contested entries into empty hexes, and multi-attacker slot-order sequencing were already covered by the M5 combat test suite; ticked after audit.
- **Tests:** `tests/test_db_economy_m6.py` extended (4 new tests). Full suite: 68 passed; ruff/mypy clean.

### M4 — turn engine completed (tasks 4.1–4.6)
**Scope:** lifecycle, intake limits, validation breadth, seed disclosure, AFK defaults, income actionability

- **Verification breadth (4.1/4.5):** deadline resolution with an AFK player applies inactive defaults (troops hold via defaulted defend intents; unassigned attacks repelled and return to origin); explicit all-pass (empty actions + `pass`) resolves the window immediately; turn window configurable via `turn_length_seconds` and rotated on advance.
- **Rate limiting (4.2):** HTTP test exercises the per-credential token bucket (10 req/s sustained, burst 20) on `POST /turn/actions` — sustained excess yields `429 rate_limit`, and a second credential's bucket is independent.
- **Validation breadth (4.3):** non-adjacent and impassable (water non-ford) destinations rejected with `invalid_action`; friendly converging merges apply at resolution; friendly head-on swaps apply; enemy head-on swaps resolve as staged combat (each move classifies as an attack by start-of-turn destination; first assignment wins the exchange with the counter-attacker lost en route).
- **Seed disclosure (4.4):** new test reproduces every persisted combat die of a resolved turn from the disclosed `last_turn_seed` (per contest/step/side/count context).
- **Income actionability (4.6):** `TroopInfo` carries `spawned_turn`; intake guard rejects actions on troops dated a future turn (`not_actionable_yet`); test verifies income troops spawn only in the income step at the capital and act from the following turn.
- **Tests:** `tests/test_db_turns_m4.py` extended (7 new tests), `tests/test_api_http_db.py` gains the 429 flow. Full suite: 64 passed; ruff/mypy clean.

### M5 — staged interactive combat implemented (tasks 5.1–5.13, 4.7)
**Scope:** refactor combat resolution onto the staged contest/step protocol (design decision 37)

- **Schema:** new migration `007_combat_steps.sql` — `combat_contests` (per-target attack contests, kind `occupied`/`contested_entry`, winner tracking) and `combat_steps` (ordered per-step dice `dice_a`/`dice_b`, committed counts, submitted index `pairs_a`/`pairs_b`, per-step status `awaiting_assignment`/`resolved`/`repelled`/`forfeited`); `attacks.contest_id` links units to contests; legacy `attack_pairs`/`attack_dice` dropped.
- **Formation at intake:** accepted move intents now materialize/extend attack units and contests in `submit_actions` (`combat.form_attack_for_move`), so combat steps are addressable by the dice/assignment endpoints during the window. Steps always materialize for the lowest attacker slot/pair without one, keeping resolution order deterministic (5.8) regardless of declaration order; pending steps re-derive when the participant set changes.
- **Step resolution:** each step rolls one die per troop committed/present at that step (`roll_dice` derives deterministically from turn seed + match/turn/contest/step/side/count); index-only injective assignments resolve the step immediately (occupied: attacker-only submission; contested pair: both sides submit, each side's assignment picks the opposing dice its dice attack, ties produce no loss); outcomes apply before the next step is exposed; sole survivors occupy; entrenchment +1 (capped 6) applies to defense comparisons; tenure resets on capture.
- **Window semantics (4.7):** the turn window stays open while any step awaits a required assignment; explicit all-pass ends the window early; window close applies per-step timeout/forfeit — unassigned occupied sub-resolution repelled (troops return to origin), unassigned contested pairing side forfeits (loses `min(committed_self, committed_opponent)` troops).
- **API/OpenAPI (5.12):** `AttackUnit` now carries `contest_id`/`step_index`/`step_status`; `DiceState` is step-scoped; `AssignmentResponse` gains `step_status`; occupied-step dice are attacker-fetch-only (defender credential → 403).
- **Tests:** `tests/test_db_combat_m5.py` rewritten for the staged flow — 17 DB tests covering pooled dice counts, intake formation, slot-order steps, contested 2-way/3-way (mutual forfeit, sole survivor occupies), tie-no-loss, both-side submissions, all-pass early resolve with pending steps, window retention, repelled/eliminated mid-sequence, entrenchment and tenure reset, dice determinism; HTTP suite updated to contest/step injection. Full suite: 55 passed; ruff/mypy clean.

### M4↔M5 review — staged interactive combat (accepted defaults, spec/plan draft)
**Scope:** `core-game-loop` design/spec/contract/task alignment for 5.7/5.8 and interactive combat timing

- **Review finding:** current end-of-turn batch attack formation/resolution (with pre-rolled, context-fixed attack records) cannot satisfy spec-required **5.7** per-pair contested assignments/dice with cumulative losses or **5.8** per-sub-resolution defender state/dice against evolving occupants within the turn window.
- **Accepted decisions (defaults):** (1) staged/stepwise interactive combat within the turn window (form addressable contests; per pending step/pair expose dice for troops/state at that step, accept index-only assignments, apply outcomes/losses immediately, advance; deadline/timeouts per step); (2) explicit contest + step/pair data model and step-aware combat API/OpenAPI (breaking pre-playable changes acceptable); (3) timeout/forfeit at step granularity — 5.8 unassigned attacker sub-resolution repelled, 5.7 unassigned pairing side forfeits that pairing per documented deterministic rule; (4) contested-entry pair ties produce no troop loss to either side (symmetric), distinct from occupied-defense defender-wins-ties; (5) window remains open while required combat steps are pending (explicit all-pass ends early and times out pending steps; submitting all troop actions alone does not bypass pending combat); (6) prioritize M4↔M5 lifecycle/model refactor before completing 5.7/5.8 to spec; orthogonal M4/M6/M3 hardening may proceed in parallel.
- **Amendments applied:** amended `design.md` (decisions 1–5, 24, 25, 29 amended; new decision 37 "Staged interactive combat protocol (contests and steps)"; new refactor risk), `specs/game-loop|combat|actions|api/spec.md` (staged combat steps, per-step dice/assignments, per-step timeout/forfeit, contested tie = no loss, window retention semantics), `openapi.yaml` (step-aware `AttackUnit`/`DiceState`/assignment schemas + endpoint descriptions), `tasks.md` (new 4.7, 5.11–5.13; 5.7/5.8 restated to staged semantics), and `BUILD_PLAN.md` (M5 scope now 5.1–5.13 + 4.7). Implementation refactor pending (tasks 5.11–5.13).

### M8 / War-room (in progress)
**Scope:** spectator access (Policy A, creator-minted per-match token)

- **Schema/API:** migration `006_spectator.sql` adds `matches.spectator_token` fields; added creator-only `GET/POST /matches/{match_id}/spectator-token` endpoints to mint/retrieve and rotate spectator tokens with audit logging.
- **Tests:** extended `tests/test_api_http_db.py` to verify spectator token mint and rotation flow.

### M3 - Match lifecycle & identity (in progress, `777a0b9`)
**Scope:** `core-game-loop/tasks.md` 14.1-14.6, 8.2-8.4, 4.1 (minimal)

- **Tests:** added `tests/test_db_concurrent_matches.py` covering concurrent match isolation (`14.7`) and `tests/test_api_http_db.py` covering HTTP create/join/start/state/action flow, verified with DB tests.
- **Isolation hardening:** audited match-scoped persistence queries/index usage and confirmed rate-limit keys are match-scoped (`14.4`, `14.5`).

**Delivered (skeleton):**
- **Schema:** migration `002_match_identity.sql` for `bots`, `match_players` (roster/slots, per-match credentials bound to bot/match/slot), and match lifecycle/metadata columns (lobby expiry, creator, world spec/definition, roster freeze).
- **Services (`services/matches.py`, `services/ids.py`):** bot registration, match create (world seed/definition validation, starting-troops bounds), list/get, join (LOBBY, deterministic slot assignment), start (creator-only, >=2 joined, partial-start 2b-revert via M2 init, bulk load, turn 1/deadline), per-match token auth/cross-match rejection, lobby expiry to CANCELLED, minimal `GET /state` (own troops, adjacency-based visible hexes with capital designation).
- **API:** `/bots/register`, `/matches`, `/matches/{match_id}`, `/matches/{match_id}/join`, `/matches/{match_id}/start`, `/matches/{match_id}/state` wired into FastAPI with service-error mapping.
- **Tests:** DB-backed integration tests `tests/test_db_matches_m3.py` (create/join/start initial state incl. partial roster, auth/cross-match rejection, lobby/join/start rules, expiry).

**Verification:** `ruff`/`mypy` clean; `pytest` passes (DB tests skipped without configured Postgres; run M3 tests with `MOUNTAIN_WARS_TEST_DATABASE_URL`).

**Remaining in M3 scope:** `14.4` (ensure match_id/composite indexes/match-filtered queries across all persistence as it expands), `14.5` (metrics/rate-limit keys labeled by match_id), `14.7` (two concurrent matches e2e), `8.2` (troop-ownership enforcement on actions), full `4.1` turn lifecycle/resolution/early resolve. Also `8.1` endpoints/contract tests beyond subset.

### M4 - Turn engine & basic actions (in progress, `934b904`, `dbccfab`)
**Scope:** `core-game-loop/tasks.md` 4.1-4.6, 7.1-7.3, 8.1 (subset), 8.5 (basic)

**Delivered (scaffolding):**
- **Schema:** migration `003_turn_engine.sql` (turn window/seed fields, `turn_actions` log).
- **Services/API:** `services/turns.py` and `POST /matches/{match_id}/turn/actions` for action intake with per-troop/ownership checks, basic validation against start-of-turn state (look/defend/move/retreat adjacency & passability, retreat-to-friendly), pass handling, intent/action recording, and basic per-credential rate limiting.
- **Match start/state:** start now sets turn window timestamps (`window_started_at`/`window_ends_at`) and a deterministic `current_turn_seed`; `GET /state` exposes current-turn deadline/seed context and returns sliced visible hexes with adjacency visibility, same-turn look distance-2 scouting, terrain/ownership/capital info, and visible occupants (own troop IDs; enemy troop IDs hidden).
- **Turn lifecycle (foundation):** deadline/early-resolve checks (all players done/passed) with default-intent materialization, seed rotation/disclosure (`current_turn_seed` -> `last_turn_seed`), window rollover, and turn advancement/delta recording.
- **Resolution (M4 subset):** applies simultaneous non-combat intent effects for basic cases (defend/look/hold, simple moves/merges to empty/friendly, swaps, converging friendly moves) with troop position updates; attacks/contested entries and complex cases are held pending M5+ combat/economy/win pipeline integration.
- **Tests:** added/extended `tests/test_db_turns_m4.py` covering basic action intake/ownership enforcement, look visibility, duplicate-action rejection, and non-combat move resolution with early resolve/turn advance, seed disclosure, and recomputed-visibility invariant (forget-on-loss semantics).
- **Docs:** README updated to reflect M2 completion, M3 in progress, and local run notes.

**Verification:** `ruff`/`mypy` clean; `pytest` passes; DB-marked tests pass with `MOUNTAIN_WARS_TEST_DATABASE_URL` configured (including optional `MW_TEST_1M=1` window check run separately).

**Remaining in M4 scope:** complete intent/conflict/fallback resolution and full pipeline effects including combat/economy/win integration (4.1,4.3-4.6), comprehensive rate limiting and action-cap semantics (4.2), fog-of-war forget-on-loss semantics and full visibility correctness/tests (7.1-7.3), and associated API/endpoint/test coverage.

### M5 - Combat resolver (in progress)
**Scope:** `core-game-loop/tasks.md` 5.1-5.10, 8.1 (attacks subset)

**Delivered (scaffolding/partial):**
- **Schema:** migration `004_combat.sql` for attacks, committed attack troops, dice, and assignments.
- **Services/API:** `services/combat.py` and `/matches/{match_id}/attacks`, `/attacks/{attack_id}/dice`, `/attacks/{attack_id}/assignment` endpoints for listing attack units, server-rolled dice state, and injective index-based assignment submission (rejects die values).
- **Turn integration:** attack/contest detection is grouped by destination; occupied-hex attacks are pooled per attacker slot (including multiple attacker slots targeting the same defended hex) with deterministic dice. Contested entries into unoccupied hexes create per-slot `contested` attack records and are grouped by target for pairwise sequential resolution in deterministic slot order with cumulative committed-troop tracking and per-pair deterministic dice (interim pairing/assignment semantics; unassigned pairings currently produce no combat losses).
- **Resolution (subset):** pending attacks resolve in deterministic order at turn resolution (unassigned attacks repelled/timeout), with pair comparison (defender wins ties), entrenchment defense bonus (+1 capped at 6 when applicable), troop losses, attacker return-to-origin on failure/repel, and attacker occupation on successful elimination of defenders (simple occupied-hex cases). Contested groups resolve to a sole survivor occupying or all surviving troops returning; sequential occupied-hex sub-resolutions apply outcomes in order against evolving troop state in current DB reads. Early auto-resolve now preserves the assignment window when attacks remain awaiting assignment (unless all players explicitly pass), improving interactive assignment timing before deadline.
- **State reconciliation:** basic post-resolution reconciliation of affected-hex occupancy/control, `hex_state` owner/troop counts, owned-hex counters, and entrenchment tenure on control changes.
- **Tests:** `tests/test_db_combat_m5.py` covers occupied-hex attack creation, server-rolled dice persistence, pooled attack dice counts, unassigned timeout-repel resolution/outcome, assignment validation (rejects die values/non-injective pairs), occupied-hex success/failure outcomes, contested-entry attack creation with unassigned repel/return behavior (including 3-way contested no-sole-survivor repel subset), direct resolution coverage for entrenched defense bonus application, entrenchment tenure reset on capture, and multi-attacker occupied-hex attack creation/resolution ordering (slot-order subset). `tests/test_api_http_db.py` includes HTTP coverage for attack list/dice/assignment endpoints and authorization checks.

**Verification:** `ruff`/`mypy` clean; `pytest` passes; DB-marked tests pass with `MOUNTAIN_WARS_TEST_DATABASE_URL` configured.

**Remaining in M5 scope:** full contested-entry pairwise sequential resolution with per-pair dice/assignments and cumulative losses (5.7), multi-attacker outcomes against evolving defender/occupant state with correct per-sub-resolution dice semantics (5.8), interactive assignment/window timing, timeout/assignment edge cases, entrenchment tenure lifecycle updates, ownership/counter/capital side effects on capture, and broader API/integration test coverage.

### M6 - Economy and game modes (in progress)
**Scope:** `core-game-loop/tasks.md` 6.1-6.3

**Delivered (subset):**
- **Schema:** migration `005_economy.sql` adds match/player elimination and result fields.
- **Income/spawn:** basic post-resolution income (1 troop per 3 owned hexes) spawned at the current designated capital when not enemy-occupied; spawned troops available in subsequent turns.
- **Victory/elimination:** basic post-income elimination (0 alive troops), last-player-standing win, and draw on simultaneous elimination; finished matches stop advancing.
- **2-player capital swap:** detects and applies mutual designated-capital swap at end of resolution before income (basic case).

- **Tests:** added `tests/test_db_economy_m6.py` covering territory income spawning, enemy-capital income suspension, respawn-before-elimination, last-player-standing victory, and simultaneous-elimination draw.

**Verification:** `ruff`/`mypy` clean; `pytest` passes; DB-marked tests pass with `MOUNTAIN_WARS_TEST_DATABASE_URL` configured.

**Remaining in M6 scope:** capital suspension/swap nuances, respawn-vs-elimination edge cases, configurable income ratio, and full Domination rule coverage/tests.

## M2 - Persistence & map I/O (`54c8ac0`)
**Scope:** `core-game-loop/tasks.md` 3.1–3.5

**Delivered** (`src/mountain_wars/db/`, config, tests):
- **Schema & migrations (3.1):** idempotent SQL migration `db/migrations/001_initial.sql` + runner `db/migrate.py` (applies in order, records in `schema_migrations`, safe to re-run). Tables: `worlds`, `matches`, static `match_hex_terrain`, dynamic `hex_state`, `owned_hex_counters`, `troops` (stable match-scoped `troop_id`), `intents`, `turn_deltas`, `entrenchment_tenure` (per hex/controlling slot), `designated_capitals` (per match/slot); all `match_id`-scoped with composite indexes including `(match_id, q, r)` where relevant.
- **Bulk load & initial state (3.2):** `persistence.bulk_load_world_definition` (COPY-based bulk load) and `initialize_match_state` — binds joined slots/capitals in deterministic order, places `starting_troops_per_player` at bound capitals (capital-only ownership/counters), persists designated capitals, reverts unfilled-slot capitals to non-capital unowned hexes retaining terrain, initializes entrenchment tenure at turn 1.
- **Windowed queries (3.3):** `query_window_hexes` over indexed `(match_id,q,r)` bbox, joins dynamic/terrain/capital state, and clips results to in-bounds hexes even when the window extends beyond bounds (no full-map read).
- **Owned-hex counters (3.4):** transactional `transfer_hex_ownership` (row-locked hex_state update + counter adjustments) and `get_owned_hex_count`.
- **Turn deltas & resume (3.5):** `record_turn_delta`, tenure helpers (`upsert/reset_entrenchment_tenure`), `set_designated_capital`, and `load_match_resume_state` to restore match/hex ownership, troops (incl. `troop_id`s), tenure, designated capitals, counters, and turn number.
- **Config/deps:** added `psycopg[binary,pool]` and `database_url`/`test_database_url` settings; DB test fixtures (`tests/conftest.py`) and `db` pytest marker.

**Verification:**
- `python -m ruff check .` clean; `python -m mypy src tests` clean.
- `python -m pytest -q`: 19 passed, 5 skipped (existing non-DB tests pass).
- DB-backed M2 tests implemented in `tests/test_db_persistence.py` (migrations idempotent, full/partial roster init, windowed+clipped queries, concurrent ownership/counter consistency, turn-delta/resume). They are skipped without a configured Postgres test DB. Run with `MOUNTAIN_WARS_TEST_DATABASE_URL` (or `TEST_DATABASE_URL`); optional `MW_TEST_1M=1` runs the window query against a ~1M-hex synthetic map (radius 577).

## Documentation scaffolds (`05f3b13`)
- Added `docs/BOT_AUTHORING.md` (bot/player-client guide, WIP) and `docs/OBSERVABILITY.md` (runtime/ops playbook, WIP).
- Updated `README.md`, `BUILD_PLAN.md`, and `tasks.md` to treat docs as first-class deliverables (bot-authoring validated by M8 e2e; observability playbook in M10).

## M1 — World core, pure/deterministic (`0b13559`)
**Scope:** `core-game-loop/tasks.md` 2.1–2.6

**Delivered** (`src/mountain_wars/world/`):
- Axial hex model/bounds/adjacency (`coords.py`): hexagonal bounds `max(|q|,|r|,|q+r|) <= R`, in-bounds validation, 6 neighbor offsets, bounds-filtered neighbors, hex distance.
- Seeded deterministic world generation (`generator.py`) with configurable radius/water ratio.
- Capital placement/validation (per-slot, separation constraints, in-bounds/on land or city) and ford placement/validation (crossable water with opposite-side land/city adjacency) with reachability checks (unreachable capitals reported).
- JSON world definitions (`model.py`, `definition.py`) and CLI/in-server paths (`cli.py`, `python -m mountain_wars.world.cli`).

**Verification:** unit/determinism/rejection/reachability tests and CLI load test added; `ruff`, `mypy`, and `pytest` passing at milestone completion.

## M0 — Scaffold & CI (`375f653`)
**Scope:** `core-game-loop/tasks.md` 1.1–1.2

**Delivered:**
- Python 3.12+ project skeleton (`pyproject.toml`, src layout `src/mountain_wars/`) with FastAPI app (`main.py`), config (`config.py`, env `MOUNTAIN_WARS_*`), and structured logging (`logging.py`).
- Smoke tests (`tests/test_smoke.py`) and dev tooling (pytest, ruff, mypy).
- GitHub Actions CI (`.github/workflows/ci.yml`) for lint, type check, and tests.

**Verification:** app boots/health responds; smoke tests, ruff, and mypy passing.
