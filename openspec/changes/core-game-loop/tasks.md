## 1. Project scaffolding

- [x] 1.1 Create Python project skeleton (pyproject.toml, FastAPI app, config module, structured logging) and verify the app starts and a smoke test passes via `pytest`
- [x] 1.2 Set up CI pipeline (lint, type check, test) and verify it runs on commit

## 2. World generator

- [x] 2.1 Implement hex grid model with axial coordinates, hexagonal map bounds of radius R centered at (0,0) (`max(|q|,|r|,|q+r|) <= R`), and coordinate-computable adjacency; verify unit tests cover the six neighbor offsets, in-bounds predicate, bounds filtering, and rejection of out-of-bounds references
- [x] 2.2 Implement seeded terrain generation with configurable size R and water ratio (default ~25%) within bounds; verify a determinism test shows identical output for the same seed and parameters
- [x] 2.3 Implement capital placement on land with configurable min 25% / max 75% of map radius R separation (from center/radius R); verify unit tests reject placements that violate either bound and ensure all capitals/content are in-bounds
- [x] 2.4 Implement ford placement (single crossable water hex adjacent to land on opposite sides) within bounds; verify unit tests check ford width and opposite-side land adjacency
- [x] 2.5 Implement reachability validation via land + ford hexes; verify a test rejects a world with an isolated capital and reports the unreachable capitals
- [x] 2.6 Implement JSON world definition output with both a standalone CLI and an in-server code path; verify the CLI writes a definition file the server can load

## 3. Persistence layer

- [x] 3.1 Create the PostgreSQL schema (worlds, matches, hexes, troops with stable match-scoped troop_id, pending actions/intents, turn deltas, entrenchment tenure per (hex, controlling player), designated capitals per (match, player)) with idempotent migration scripts; verify migrations run cleanly twice in a row
- [x] 3.2 Implement bulk loading of world definitions at match start and initialize match state: bind joined players to slots/capitals in deterministic roster/slot order, place `starting_troops_per_player` troops per joined player at their bound capital with capital-only ownership/counters, persist designated capitals, revert unfilled-slot capitals to non-capital unowned hexes retaining underlying terrain, and initialize control tenure (including initial placement as turn 1 control); verify initial state matches the spec for full and partial rosters and respects starting-troops bounds/defaults
- [x] 3.3 Implement windowed coordinate queries backed by a composite (q, r) index; verify a bounding-box query on a 1M-hex map returns only in-bounds window hexes (including when the window extends beyond bounds) and does not load the full map into memory
- [x] 3.4 Implement transactional per-player owned-hex counters updated on every ownership change; verify a concurrency test keeps counters consistent under simultaneous updates
- [x] 3.5 Implement per-turn state delta persistence including entrenchment tenure updates/resets on control changes and designated-capital updates (2p mutual swap); verify a match resumes from the last persisted turn after a simulated server restart with no loss of ownership, troops (including troop_ids), tenure, designated capitals, or turn number

## 4. Turn engine

- [x] 4.1 Implement turn lifecycle with configurable window (default 30s), deadline resolution, and early resolution when all players pass, following the pipeline: Window → resolve intents (simultaneous from start-of-turn) → income → win check/advance; verify integration tests cover deadline and early-resolution paths (M3: minimal start/turn-1 deadline scaffolding in place)
- [x] 4.2 Implement action intake enforcing one action per troop per turn (by troop_id) plus per-bot rate limiting and a per-turn action cap (troops controlled); apply v1 default rate limit 10 req/s sustained, burst 20 per match credential for bot turn-interaction endpoints; verify tests reject a troop's second action and excess-rate submissions (`429 rate_limit`)
- [x] 4.3 Implement action/intent validation against start-of-turn state for move (adjacent land/ford; enemy target declares attack; friendly target is valid merge), defend, retreat (adjacent friendly-occupied hex only, including at resolution), and look; classify move/merge/attack by start-of-turn destination; verify invalid targets rejected with invalid-action errors, intents invalidated at resolution hold position, friendly converging merges succeed, and head-on swaps resolve successfully
- [x] 4.4 Implement per-turn seeded RNG and post-turn seed disclosure; verify a test reproduces every die of a resolved turn from the disclosed seed
- [x] 4.5 Implement the pass action and inactive-player defaults (hold position, repel unassigned attacks); verify early resolution and AFK behavior with tests
- [x] 4.6 Ensure income-spawned troops are created only in the income step and are not actionable until the next turn; verify spawned troops cannot act in the turn they are awarded
- [x] 4.7 Implement staged-combat window semantics (design decision 37): attack/contest declarations materialize as addressable combat steps during the window; the window remains open while required step assignments are pending (deadline still expires); explicit all-pass ends early and resolves pending steps with timeout/forfeit rules; verify tests cover pending-step window retention, deadline expiry with pending steps, and all-pass early resolve with pending steps

## 5. Combat resolver

- [x] 5.1 Implement attack unit formation pooling all troops entering a target hex per (target hex, attacker); verify a 5-troop pooled attack rolls 5 attack dice
- [x] 5.2 Implement server-side dice rolling (one attack die per attacking troop, one defense die per defending troop); verify unit tests cover roll counts on both sides
- [x] 5.3 Implement GET /attacks/{id}/dice returning own and opposing dice keyed by index; verify an API test matches the spec's dice-state scenario
- [x] 5.4 Implement PUT /attacks/{id}/assignment with injective index-pair validation; verify tests reject assignments containing die values and non-injective pairings
- [x] 5.5 Implement pair resolution (higher number wins, ties go to defender, unpaired dice unused) applying entrenchment defense modifier (+1 to defense die result, capped at 6) when applicable; verify unit tests cover a tie, a win, a loss, and entrenched vs non-entrenched comparisons
- [x] 5.6 Implement occupied-hex attack outcomes (all defenders eliminated → attacker occupies with survivors; otherwise survivors return to origin); verify both paths with tests
- [x] 5.7 Implement contested entry resolution as pairwise sequential staged steps with cumulative losses in deterministic slot order (pairs `(s1,s2),(s1,s3),(s2,s3),...`; per-pair dice for troops still committed; both sides submit per-pair index assignments; losses applied immediately, out at 0; tied pair eliminates no one; unassigned side forfeits the pairing); verify 2-way, 3-way mutual repel, sole-survivor-occupies, tie-no-loss, and forfeit paths with tests
- [x] 5.8 Implement multiple attackers into the same occupied hex as sequential staged sub-resolutions in deterministic slot order, with defense dice rolled for troops present at each sub-resolution, per-sub-resolution attacker assignment, outcomes applied before the next sub-resolution, and subsequent attackers resolving against the resulting state; verify tests cover defender-eliminated-mid-sequence, repelled-mid-sequence, and multi-attacker outcomes
- [x] 5.9 Implement timeout repel (unassigned attacks return troops to origin); verify a test repels an attack with no assignment at deadline
- [x] 5.10 Implement entrenchment tenure tracking per (hex, controlling player): control starts at gain/occupy turn T (incl. initial placement turn 1), entrenched at T+4 while continuous, applies to all defending troops in hex (defense-only, +1 capped at 6), reinforcements assume bonus, reset on loss of control; verify tenure, reset, and reinforcement scenarios with tests
- [x] 5.11 Implement the staged combat data model (design decision 37): contest/step entities (e.g. `combat_contests` + per-contest ordered steps/pairs, kind `occupied`/`contested_entry`) with idempotent migration and deterministic per-step dice derivation from the turn seed (+ match/turn/contest/step/side); verify migrations run cleanly twice and per-step rolls are reproducible from the disclosed seed
- [x] 5.12 Implement step-aware combat APIs: attack/contest listing with `kind`/contest/step fields, dice-state fetch for the unit's pending step, and per-step assignment (attacker for occupied sub-resolutions; both sides for contested pairings); update OpenAPI/contract tests to match; verify API tests cover pending-step dice/assignment flows and authorization for both-side contested submissions
- [x] 5.13 Refactor resolution off the interim batch-resolve model onto staged steps: form contests/attacks during the window, advance/expose steps in deterministic order, apply outcomes/losses per step, and resolve window-close pendings with timeout/forfeit rules; verify integration tests port/update the existing M5 DB/HTTP suites to the staged flow (declare → dice → assign → resolve per step)

## 6. Economy and game modes

- [x] 6.1 Implement territory income in the pipeline's income step (1 troop per 3 occupied hexes, configurable, after intent resolution/ownership updates and any 2p mutual capital swap), capital spawning at current designated capital, and enemy-capital suspension (lifted on re-invade or vacate); verify tests cover a 7-hex player receiving 2 troops (actionable next turn), a captured/held capital yielding zero, suspension lifted when vacated, 2p mutual swap with normal income after swap, and spawned troops not acting in the award turn
- [x] 6.2 Implement Domination victory (v1, sudden_death TODO): capital capture as income denial (not instant win), 2-player mutual capital swap at end of step 2, elimination at 0 troops after income (respawn possible if eligible), and last-player-standing win; verify tests cover capture/hold/regain, 2p mutual swap, non-mutual no-swap, post-income elimination, respawn before elimination, and last-standing victory
- [x] 6.3 Implement draw on simultaneous total elimination/mutual annihilation (all remaining players 0 troops after income in same turn); verify a simultaneous wipe ends the match in a draw with no winner

## 7. Fog of war

- [x] 7.1 Implement adjacency visibility with forget-on-loss; verify a test shows a hex disappearing from state once no friendly troop is adjacent
- [x] 7.2 Implement sliced state responses (own troops + visible hexes only, unseen hexes reported unknown); verify an API test shows enemy positions outside visibility are absent
- [x] 7.3 Implement look-based scouting (distance-2 visibility for the remainder of the turn); verify scout vision reverts to the adjacency rule at turn end

## 8. API

- [x] 8.1 Implement the OpenAPI-documented REST endpoints: POST /matches, POST /matches/{match_id}/join, POST /matches/{match_id}/start, GET /matches, GET /matches/{match_id}, GET /matches/{match_id}/state, POST /matches/{match_id}/turn/actions, GET /matches/{match_id}/attacks, GET /matches/{match_id}/attacks/{attack_id}/dice, PUT /matches/{match_id}/attacks/{attack_id}/assignment, GET /matches/{match_id}/map/window, GET/POST /matches/{match_id}/spectator-token, GET /matches/{match_id}/replay, GET /matches/{match_id}/bots/{bot_id}/stats, GET /bots/{bot_id}/stats; verify Schemathesis contract tests pass against the published OpenAPI document (including `capital_player_id`, domination mode, bounds/window clipping, entrenchment fields)
- [x] 8.2 Implement per-bot authentication and authorization (per-match credentials, troop ownership by troop_id); verify a test rejects a player-A bot acting on a player-B troop and rejects cross-match credentials
- [x] 8.3 Implement bot registration (persistent bot_id and secret) and per-match credential issuance bound to (bot, match, slot); verify the same bot_id is reported across matches with distinct per-match credentials
- [x] 8.4 Implement POST /matches/{match_id}/join (LOBBY only, available slot, bind bot_id and return per-match credentials), POST /matches/{match_id}/start (creator-only, minimum 2 players), and lobby expiry to CANCELLED (default 24h); verify join/start rejections and expiry of stale lobbies
- [x] 8.5 Verify attack units form from move actions with server-assigned attack_ids, including contested entries into empty hexes and multi-attacker sequencing cases as specified

## 9. War-room viewer

- [ ] 9.1 Implement the web viewer (canvas or SVG hex map) polling GET /map/window (>=30s, respecting rate limits) after each turn; verify a manual check shows ownership and troop updates within one turn of resolution
- [x] 9.2 Implement viewport culling and zoom-level aggregation; enforce/configure max in-bounds hexes per window request (v1 default 25,000) with tiling for larger views; verify a test renders a 1M-hex map zoomed out as aggregated/tiled regions while fetching only compliant windows

## 10. Reference bot

- [x] 10.1 Implement a reference Python bot that fetches state, declares actions, fetches dice-state, and submits assignments within the window; verify an e2e test plays a full match to completion against a second bot
- [x] 10.2 Write and maintain `docs/BOT_AUTHORING.md` (game overview/mechanics, API & dice-assignment protocol, how to build a player/bot client, examples) and provide a minimal example client aligned with it; verify end-to-end play tests (multiple bot clients, full match completion) validate the instructions and OpenAPI contract

## 11. Observability

- [x] 11.1 Implement Prometheus metrics (turn duration, action rate, errors, timeout/repel counts) and expose the metrics endpoint; verify a metrics test records a resolved turn
- [x] 11.2 Implement structured logging and alert rules (turn-resolution failures, downtime); verify an alert test fires on a simulated resolution failure
- [x] 11.3 Implement correlated structured logs (request_id on every line; match_id and turn on game lines) and verify all log lines for a failing turn share correlation IDs
- [x] 11.4 Implement SLO metrics (resolution punctuality within 5s of deadline, API p99 under 500ms, uptime) with multi-window burn-rate alerts and verify an alert fires on a simulated burn-rate breach
- [x] 11.5 Implement publicly readable GET /matches/{match_id}/replay (initial seed, world definition reference, per-turn actions, dice results, winner/result), available for ACTIVE and FINISHED (ACTIVE snapshot through latest resolved turn), and verify a replay reconstructs the match deterministically
- [x] 11.6 Implement publicly readable GET /matches/{match_id}/bots/{bot_id}/stats (actions per turn, time-to-submit distribution/percentiles, timeout count, combat outcomes, result) and verify stats for both an ACTIVE and a FINISHED match
- [x] 11.7 Implement publicly readable GET /bots/{bot_id}/stats (matches played, win rate, per-match performance trends) and verify the aggregate view supports comparing bot versions
- [x] 11.8 Write `docs/OBSERVABILITY.md` (runtime/operations playbook): document what is shown where (metrics, structured logs/correlation IDs, SLOs/alerts, replay and bot-stats endpoints, war-room signals) and runbooks for common incidents (turn-resolution failures, latency/SLO burn, downtime/recovery, spectator-token misuse)

## 12. Change-1 test battery

- [x] 12.1 Run the full unit test suite via `pytest` and verify all tests pass
- [x] 12.2 Run Schemathesis contract tests against the OpenAPI document and verify no contract violations
- [x] 12.3 Run integration tests covering a full turn cycle (declare → fetch dice → assign → resolve → next turn) and verify state transitions match the specs

## 13. Deployment

- [ ] 13.1 Register the service as a FreeBSD rc.d service with auto-restart; verify the service comes back up after being killed
- [ ] 13.2 Set up automated Postgres backups, dynamic DNS, and firewall/SSH hardening; verify a backup restore succeeds
- [ ] 13.3 Configure uptime alerting; verify an alert fires when the service is stopped

## 14. Multi-match isolation and match lifecycle

- [x] 14.1 Implement match lifecycle (LOBBY / ACTIVE / FINISHED / CANCELLED) with explicit join flow and roster freeze at the first turn; verify tests reject join attempts after activation or when full/not in LOBBY
- [x] 14.2 Implement match creation via CLI and POST /matches (world definition or seed plus generator parameters, player_count slot capacity 2-4, mode, turn length, starting_troops_per_player default 3 within bounds), including initial state on start (`starting_troops_per_player` per joined player at bound capital, capital-only ownership, unfilled-slot capitals reverted); verify a created/started match (full or partial roster >=2) runs with the specified parameters and correct effective initial state
- [x] 14.3 Namespace all API paths under /matches/{match_id} and issue per-match credentials; verify a credential from match A cannot act in match B
- [x] 14.4 Add match_id to all persistence tables with composite indexes and match-filtered queries; verify two concurrent matches cannot observe each other's state
- [x] 14.5 Label metrics and rate-limit keys by match_id; verify per-match isolation in metrics and rate limiting
- [x] 14.6 Add match listing (GET /matches with state and roster) and verify open lobbies are discoverable
- [x] 14.7 Run two concurrent matches end-to-end and verify both resolve turns independently with no cross-match interference
