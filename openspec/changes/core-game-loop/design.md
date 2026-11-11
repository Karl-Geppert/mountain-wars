## Context

Greenfield game server (see proposal.md — Why). The design must satisfy the north star — robust, secure, reliable, quick — on a single FreeBSD box, for 2–4 players on maps up to 1M+ hexes, with bots in any language playing over REST. Constraints that shape the approach:

- Bots are untrusted clients: dice and state must be server-authoritative, and clients must never be able to forge values.
- 1M+ hex maps cannot live in server memory; only the active working set may be loaded.
- The 30-second turn window must cover declaration, dice-state fetch, and assignment, so bot-side time budgeting is real.
- Determinism (seeded RNG, integer math) is required for property tests, e2e tournaments, and golden-master drift detection in change 2.

## Goals / Non-Goals

**Goals:**
- A playable vertical slice: world generation → match setup → timed turns → resolution → win, via REST API
- Server-authoritative combat protocol where clients submit indices only
- Persistence design that scales to 1M+ hexes without in-memory full-map loading
- Deterministic, reproducible matches from seed to result
- Observable operations (metrics, structured logs, alerts) and a CI test baseline (unit, contract, integration)

**Non-Goals (deferred):**
- Port sea-lane crossings (change 3), neutral city-states/treaties, entrench action, additional terrain types
- Property, mutation, e2e, and drift-detection test batteries (change 2)
- Neo4j analytics, hybrid cloud deployment, recaptured-capital supply penalty
- WebSockets / push updates (bots poll; polling is sufficient at 30-second turn cadence)

## Decisions

**1. Single 30-second window per turn, simultaneous resolution.** All actions, dice-state fetches, and assignments land inside one configurable window; the server resolves everything at deadline (or early when all players pass). Alternatives considered: split phases (declare phase + assign phase) — rejected, more server state machinery for little gain; per-attack timers — rejected, complex. Consequence: bots must budget the window; slow attackers are repelled (decision 6).

**2. Server-authoritative dice with index-only assignments.** The server rolls all dice (1 per troop, both sides). The attacker fetches dice-state (own rolls + opposing rolls, keyed by index) and submits an injective index→index pairing. Die values are never accepted from clients, so fake rolls are impossible. Attack units form server-side from move actions — moving into an enemy hex declares the attack and the server assigns the attack_id — so there is no separate attack-declaration endpoint, and contested entries into empty hexes emerge the same way. Alternatives considered: clients roll and submit values — rejected outright (forgeable). Alternative: server picks the pairing — rejected, removes the attacker's strategic assignment choice that the game design calls for.

**3. Attacker-chosen pairing with full information, defender wins ties.** The attacker sees the opposing dice before pairing, making assignment a real tactical decision; ties favor the defender (Risk-standard). Unpaired dice are unused, so a 5-vs-2 attack commits at most 2 pairs.

**4. Contested entry resolves symmetrically.** Two entrants into an empty hex each roll attack dice against the other and each submits its own assignment. If both retain a troop, neither occupies the hex and survivors return to origin; if one side is wiped, the other occupies. Three-way entries are resolved pairwise in deterministic player order (edge case documented in tests).

**5. Timeout → repel.** Attacks without a submitted assignment at deadline are repelled (troops return to origin). Alternatives: greedy auto-assign — rejected, adds default-pairing logic and rewards slow bots; attack voided with penalty — rejected as needlessly harsh. Repel is the simplest correct rule and produces a useful timeout metric for bot authors.

**6. Attacks are committed on declaration.** No retraction after dice are rolled — prevents recon-by-attack (peeking at defense dice for free).

**7. Per-troop actions with unlimited stacking.** Each troop takes exactly one action per turn (look / move / defend / retreat); any number of friendly troops may share a hex. Attack units pool per (target hex, attacker), so "nominate how many troops move" is expressed by which troops are moved.

**8. Axial coordinates; adjacency is computed, not stored.** Hex neighbors are derived from (q, r) formulas, so no edge table is needed and Postgres is a natural fit (a graph DB would store redundant data). Map queries are windowed bounding boxes over a composite (q, r) index; the server holds only the action-affected working set in memory.

**9. Postgres for world + state, with owned-hex counters.** Static terrain is bulk-loaded once per match; dynamic state (ownership, troop stacks, pending actions) is written as transactional per-turn deltas. A per-player owned-hex counter updated on every ownership change makes income O(players), never O(map). Neo4j was considered and deferred to analytics.

**10. Seeded world generator with validation, CLI + in-server fallback.** Deterministic generation (seed + parameters → identical JSON) makes favorite maps reproducible. The generator enforces capital placement (min 25% / max 75% of map radius, configurable), ford placement (one hex wide, land on opposite sides), and rejects worlds where any capital is unreachable via land + fords.

**11. Sliced API responses, never the whole map.** GET /state returns a bot's own troops plus visible hexes and the turn deadline; GET /map/window returns a coordinate bounding box for the war-room. This keeps payloads bounded at 1M+ hexes.

**12. Fog of war as adjacency with forget-on-loss, plus distance-2 scouting.** Visibility = hexes occupied by or adjacent to a player's troops; knowledge of a hex is dropped once no friendly troop is adjacent. The look action extends visibility to distance 2 for the remainder of the turn (scouting), then reverts to the adjacency rule — giving look a real purpose beyond the automatic adjacency vision.

**13. Post-turn seed disclosure.** Each turn's result includes the RNG seed so any bot can re-roll and audit the server — a cheap integrity guarantee supporting the "secure" north star.

**14. Python/FastAPI + Postgres on FreeBSD, Prometheus/Grafana observability.** Chosen for the richest property/contract/mutation tooling (Hypothesis, Schemathesis, mutmut) and zero marginal hosting cost. FreeBSD trade-offs (no SLA, home power/uplink) are mitigated with automated backups, dynamic DNS, firewall/SSH hardening, auto-restart, and uptime alerts.

**15. Game mode (v1 domination).** v1 supports **Domination** only: capital capture **does not** end the game but causes **income suspension** for the captured capital’s owner while enemy-held (regain by re-occupy or vacate). A 2-player symmetric mutual capture triggers a **capital allegiance swap** at end of resolution (applies for income, normal rules after swap); multi-player/cycle swaps are TODO. Victory is **elimination-based** (0 troops at end of turn after income), last standing wins, simultaneous total elimination is a draw. **Future TODO:** `sudden_death` instant capital-capture-win variant.

**16. Multi-match isolation from day one.** Every resource is scoped by match_id (UUID): API paths (`/matches/{match_id}/...`), per-match API credentials, rate-limit keys, Postgres rows and composite indexes, metrics labels, and independent per-match RNG seed chains. A single FreeBSD process hosts many matches concurrently; each match's turn timer is an independent scheduler entry. Alternative: single-match globals retrofitted when a second game arrives — rejected, the retrofit would touch every layer.

**17. Always-on service with CLI/API match creation.** The server runs as a FreeBSD rc.d service; matches are created via CLI or `POST /matches` with a world definition (or seed + generator parameters), player count, mode, and turn length. Alternative: a CLI-started process per game — rejected, poor fit for concurrent games, restarts, and match discovery.

**18. Lobby-only joining.** Players and bots register while the match is in LOBBY; the roster freezes when the first turn begins. Late-join windows (e.g., 10 turns) with reserved capitals were considered and deferred — they complicate generation and balance for no v1 need.

**19. Observability as a first-class capability.** Correlated structured logs (request_id on every line; match_id + turn on game lines) make diagnostics cheap. Three SLOs — resolution punctuality (within 5s of deadline), API p99 under 500ms, uptime — are alerted on multi-window burn rates, not static thresholds. Replay export (seed + transcript + results) does double duty: bot-author tooling and change 2's golden-master fixtures. Per-bot per-match and aggregate stats endpoints are publicly readable (consistent with the war-room's god view) and give bot authors a self-improvement loop: compare bot versions across matches. Alternative: metrics-only ops observability — rejected, bot telemetry is a competitive feature, not just operations.

**20. Match lifecycle with manual start.** Matches are created in LOBBY, start only when the creator starts them with a roster of at least 2 players, and expire to CANCELLED after a configurable lobby timeout (default 24h). Inactive players hold position and their unassigned attacks are repelled, so an AFK bot never stalls or crashes a match. Mutual annihilation in a single turn ends in a draw.

**21. Initial match state.** On entering ACTIVE, each joined player starts with `starting_troops_per_player` troops stacked on their bound capital and owns only that capital hex (owned-hex counters/persistence initialized accordingly). Configurable at match creation: **default 3, minimum 3, maximum `max(3, min(floor(total_in_bounds_hexes / 1000), 500))`** (`total_in_bounds_hexes = 3R(R+1)+1`). All placed at capital.

**22. Individual troop identity.** Troops are distinct entities with stable, match-scoped unique `troop_id`s for their lifetime. State and action payloads address troops by `troop_id`, enabling unambiguous per-troop actions and tracking.

**23. Lobby join and credentials.** Matches are created via `POST /matches` (creator assigned a slot and issued creator per-match credentials) and joined via `POST /matches/{match_id}/join` (registered bot presents identity, claims an available LOBBY slot, receives per-match credentials bound to that bot/match/slot). Roster/slots are frozen at ACTIVE; joins rejected when full or not in LOBBY.

**24. Turn resolution pipeline and timing.** Pipeline per turn: (1) Window (declare/fetch/assign against start-of-turn state). (2) Resolve intents simultaneously from start-of-turn positions — validate intents against start-of-turn, form attacks, resolve combat/assignments with required deterministic sequencing, apply movement/occupancy/ownership. (3) Income — award/spawn at capitals after resolution/ownership updates; spawned troops do not act until the next turn. (4) Win/elimination/draw check, persist, advance.

**25. Multi-attacker resolution into an occupied hex.** When multiple players attack the same defender-occupied hex in one turn, attacks resolve sequentially in deterministic player order; the defender defends with troops currently present at each sub-resolution. If the defender is eliminated and the hex state changes, subsequent attackers resolve against the resulting state.

**26. Friendly move/merge and intent fallback.** Moving into an adjacent passable hex occupied by friendly troops is a valid non-attack merge. Move/retreat intents are validated against start-of-turn state; if an accepted intent cannot be applied at resolution (e.g., destination no longer valid under simultaneous conflicts), it fails at resolution and the troop holds position.

**27. Spectator credential issuance (Policy A — creator-minted, per match).** Each match has a **per-match spectator token** (used with the `SpectatorToken` scheme for god-view `/matches/{id}/map/window`). The **match creator** may mint/retrieve (and rotate) this token at any time from **LOBBY through match end (FINISHED/CANCELLED as applicable)** via a creator-only endpoint authenticated with the creator’s per-match bot credential. The token is scoped to the `match_id`, is **not** valid for mutating/bot endpoints, and bot match tokens are not valid for spectator endpoints.

*Tradeoffs considered (record):*
- **A. Creator-minted, per match (chosen):** per-match scope, available lobby→end, simple control point. *Mitigates casual leakage and keeps spectator access distinct from bot play; however it does **not** prevent a determined bot author from cheating if they obtain/share the token (creator discretion/leakage), and issuance to/by match participants means a participant with creator access could misuse it. Stronger anti-cheat would require restricting issuance to non-participants, vetting, and/or delaying/limiting the god view.*
- **B. Public mint, per match:** anyone can obtain anytime. *Maximizes openness but provides **no** protection against a bot self-serving the god view to cheat.*
- **C. Separate spectator registration/secret:** distinct identities/credentials. *Prevents accidental reuse but offers limited anti-cheat unless issuance is vetted/limited (a bot author can also register as spectator).*
- **D. Delayed/restricted god view:** per-match token with delayed or post-match-only visibility. *Strong against live cheating but degrades live spectating/war-room value.*
- **Operational note:** spectator load scales with request rate, window/payload size, DB reads, and connections on a single box (poll ~30s with bounded windows favors hundreds; large windows/fast polling far fewer). Spec/API should bound window size/hex count and rate-limit spectator access.

**v1 safeguards/UX (Policy A):** treat spectator tokens as observer-only and **do not share with active match participants or their bots** (sharing enables cheating). Server SHALL emit **audit log** entries for spectator token mint/retrieve/rotate (match_id, creator/actor, timestamp); no hard restriction preventing a participant-creator from obtaining the token. **Future TODO:** stricter competitive modes (non-participant-only issuance, delayed god-view, post-match-only access).

**28. Roster, player count, and partial-start capitals (2b-revert, terrain a).** v1 supports **2–4 players**. `player_count` at create is the fixed **slot/capital capacity** (and must match world generation, one designated capital per slot). Slots `1..player_count` are **auto-assigned in deterministic roster/slot order** (creator on create; joiners claim available slots) — this order is the canonical player/slot binding. The creator may start when `joined >= 2` (up to `player_count`); roster freezes to joined players and **effective player count = joined roster size**. At start, joined players are bound to slots/capitals in deterministic roster/slot order; each starts with 3 troops on their bound capital owning only that capital. Any **unfilled slot’s designated capital reverts** to a normal, non-capital hex **retaining its underlying terrain**: unowned, no initial troops, no capital status.

*Tradeoffs considered:* **2a full roster required** (simplest invariant, blocks starts when no-shows). **2b + generate-at-start** (flexible but problematic for fixed definitions and changes effective parameters). **2b-revert (chosen):** works for seed and definition worlds without regeneration, avoids orphan player-capitals, and reduces blocked starts; tradeoff is a map generated for `player_count` may be played by fewer (roomier/different balance, former-capital sites become neutral non-capital hexes). Retaining underlying terrain preserves map layout.

**29. Deterministic player order and N-way resolution (pairwise sequential, 3a).** The canonical **deterministic player order** is **ascending slot number of effective players** (frozen roster/slot order) and SHALL be used for all ordered combat/sequencing. Multi-attacker-vs-occupied resolves sequentially in that order with outcomes applied per sub-resolution. Contested entry (2+ into same unoccupied hex) resolves **pairwise sequentially with cumulative losses**: participants in slot order, pairs enumerated `(s1,s2),(s1,s3),(s2,s3),...` in that order; each pair sub-resolves with troops still committed (1 die per troop, index assignments per pairing), losses applied immediately, side out at 0; after all pairs exactly one side retaining >0 occupies, else all survivors repel to origin. **Future/TODO:** single-pass N-way contest mechanic (deferred).

**30. Entrenchment bonus (hex/control-level, defense-only).** A hex becomes **entrenched** for its controlling player after **more than 3 turns** of continuous control: control tenure starts on gain/occupy turn **T** (including initial placement at match start treated as turn 1) and the hex is entrenched beginning **turn T+4** while control remains continuous. While entrenched, **all defending troops in that hex** receive **+1 to defense die results, capped at 6** (defense-only). Friendly reinforcements entering an entrenched hex controlled by the same player assume the bonus. Tenure resets when the player loses control/occupancy of the hex. Tracked as server state per (hex, controlling player) tenure and reflected in state/map where applicable.

**31. Map bounds and shape (1A, 2A, 3A, 4 reject, 5A, 6).** The valid map is a **hexagonal region of radius `R`** centered at `(0,0)` with in-bounds predicate `max(|q|, |r|, |q+r|) <= R` (total `3R(R+1)+1` hexes). `size = R` is the map radius (used for generator separation %). Coordinates outside the shape are not valid map hexes. **Out-of-bounds references are rejected** as invalid (`invalid_action`/`bad_request`) — explicit and deterministic (vs clamping, which is ambiguous/surprising, or lenient no-op, which hides errors). **Map/window queries may extend beyond bounds** but responses include only in-bounds hexes. Generator places all content/capitals/fords within bounds and uses `R`/center for separation.

**32. Capital capture, swap, and domination victory (#5).** v1 is **Domination-only** (future TODO: `sudden_death` instant capital-capture win). Occupying an enemy player’s **current designated capital** at resolution captures it (incl. undefended), causing **income suspension** for that owner while enemy-held (regain by re-invade or vacate); it does **not** transfer capital designation unless a swap occurs. In a **2-player symmetric mutual capture** in the same turn, designated capitals **swap allegiance** at end of step 2 (applies for step 3) with **normal income rules** after swap; non-mutual captures do not swap. **Multi-player/cycle swaps: TODO**. **Elimination:** 0 troops at end of turn **after income** (respawn possible if eligible at step 3). **Victory:** last standing wins (3–4p continue as players eliminated); **simultaneous total elimination/mutual annihilation = draw**. Win checked at step 4 (post-resolution, post-income). Hex state exposes **`capital_player_id`** (nullable, current designated capital owner) when visible/god-view so bots can identify capitals. Designated capital is persisted per (match, player) and mutable only via 2p swap.

**33. Non-capital city terrain (6A).** `city` terrain hexes that are not a current designated capital (including reverted unfilled-slot former capitals) have **no special gameplay effect in v1** — purely decorative/ordinary passable territory treated like land for movement, combat, visibility, and territory income. Capital-specific effects apply only via `capital_player_id`.

**34. Simultaneous intent conflicts (#7).** Intents validated vs start-of-turn and resolved simultaneously from start-of-turn positions; action classification (move/merge/attack) is based on start-of-turn destination state. **Friendly converging moves/merges** to the same passable hex succeed if individually valid/applicable. **Head-on swaps/exchanges** are allowed. **Retreat is valid only into a hex occupied by friendly troops** (world rule); if that condition is not satisfied at resolution (e.g. friendlies vacate), the retreat **fails and the troop holds position** (5A) — no retreat into empty/contested hexes to avoid edge-case complexity. Other inapplicable accepted intents fall back to hold.

**35. Rate limits and spectator window bounds (#8, v1 defaults, tunable).** Per-turn action cap = **troops controlled** (1 per troop; `pass` free). Bot turn-interaction requests rate-limited **10 req/s sustained, burst 20** per **match credential** (`429 rate_limit`). Spectator `GET /map/window`: clients SHOULD poll **>= 30s**; rate-limited **1 req/30s sustained, burst 2** per **(spectator token, client IP)**; server enforces configurable **max in-bounds hexes per request** (v1 default **25,000**) counted over bbox ∩ map bounds, rejecting over-limit with `400 bad_request` (clients tile/aggregate). All explicit v1 defaults, tunable.

**36. Turn-history and seed surfacing (#10).** `GET /state` exposes `last_turn_seed` (previous resolved turn) for in-band audit. Full deterministic history via **`GET /matches/{match_id}/replay`** (initial seed, world def ref, per-turn actions, dice results, winner/result) — **publicly readable**, available for **ACTIVE and FINISHED** (ACTIVE = snapshot through latest resolved turn). Bot improvement via publicly readable **`GET /matches/{match_id}/bots/{bot_id}/stats`** (ACTIVE/FINISHED) and **`GET /bots/{bot_id}/stats`** (aggregate). No additional per-turn history endpoint in v1.

## Risks / Trade-offs

- [30s window may be tight for bots with many troops] → Mitigation: rate limits are configurable; timeout metrics will show real bot behavior; window length is a match parameter
- [Single FreeBSD box is a single point of failure] → Mitigation: backups, auto-restart, uptime alerts; hybrid cloud remains a future option
- [Postgres write amplification on huge maps with many simultaneous actions] → Mitigation: per-turn delta writes are batched and transactional; only action-affected hexes are written
- [War-room rendering 1M+ hexes] → Mitigation: viewport culling and zoom-level aggregation; server never returns the full map
- [Three-way contested entries need pairwise resolution rules] → Mitigation: deterministic player order; covered by tests
- [Concurrent matches contend for the single process] → Mitigation: matches are independent scheduler entries; Postgres transaction isolation and match-scoped queries keep state separate; per-match rate limits bound load
- [Home internet latency for remote bot authors] → Mitigation: 30-second turns make latency irrelevant to gameplay

## Migration Plan

Greenfield — no migration. Deploy order: schema migration scripts run at service start (idempotent); the service is registered as a FreeBSD rc.d service with auto-restart; rollback is stopping the service and restoring the Postgres backup.

## Open Questions

- **Future/TODO (backlog):** server-side rendered full-map/overview image for war-room/projector (special case). Consider per-turn cached `(match_id, turn)` render, aggregated/LOD (not per-hex at 1M scale) to respect no-full-map-load, fixed projector-friendly resolution/format (e.g. PNG/WebP), spectator-auth + strict rate/cache headers, and map-size/threshold limits; separate from `/map/window`.
- **Future/TODO:** `sudden_death` instant capital-capture-win mode variant
- **Future/TODO:** multi-player/cycle mutual capital-swap rules (v1 defines 2-player symmetric swap only)
- **Future/TODO:** single-pass N-way contest mechanic (pairwise sequential chosen for v1; design TBD)
- **Future/TODO:** city/terrain gameplay effects — e.g. troop types/equipment/industrial benefits in cities; terrain-based combat or movement modifiers (city/woodland/water/open; cities/water slowing movement). (v1: non-capital cities decorative, Decision 33)
- **Future/TODO:** stricter spectator modes for competitive play — optional non-participant-only issuance, delayed god-view, or post-match-only spectator access (v1: creator-managed Policy A with guidance/audit logging).
- **Balance/tuning (future):** optional dice caps or other levers if 1-die-per-troop + entrenchment skews large-force engagements (v1 as specified)
