## Why

Mountain Wars has no runnable game yet. Players (and the bot ecosystem the game depends on) need a server that generates a world, runs timed turns, resolves per-troop actions and server-authoritative combat, enforces fog-of-war and economy, and exposes a REST API that bots written in any language can play against. This change delivers that core loop end-to-end as a playable vertical slice.

## What Changes

- World generator producing seeded, validated world definitions (hex grid, land/water/city terrain, ford crossings, randomly-placed capitals with min/max separation and reachability validation), available both as a standalone CLI and as an in-server fallback
- PostgreSQL-backed persistence: static world definitions plus dynamic per-turn state, with windowed coordinate queries so maps up to 1M+ hexes never live fully in memory
- Turn engine running 30-second (configurable) single-window turns with per-troop actions: look (distance-2 scouting), move, defend, retreat, pass
- Server-authoritative combat: server rolls all dice (1 per troop, both sides), attackers fetch dice-state and submit index-based pairings only; highest number wins each pair, ties go to the defender; contested entries and timeouts repel troops back to origin
- Economy: income of 1 troop per 3 occupied hexes (configurable), spawning at the player's capital, suspended while the capital is enemy-held
- Fog of war: visibility limited to hexes adjacent to (or occupied by) a player's troops, with knowledge forgotten when a hex leaves sight
- Two selectable game modes: Sudden Death (capture the enemy capital) and Domination (last player with troops)
- REST/OpenAPI bot API plus a web war-room viewer that renders the map state, refreshed each turn, with viewport culling for huge maps
- Match lifecycle (LOBBY / ACTIVE / FINISHED / CANCELLED) with creator-started matches (minimum 2 players), lobby expiry, lobby-only joining, CLI and `POST /matches` creation, and full multi-match isolation (match_id namespaming of API paths, credentials, rate limits, database rows, metrics, and RNG seed chains) so several games can run concurrently on one server
- Observability: correlated structured logs (request_id + match_id + turn), SLOs with burn-rate alerts, match replay export (doubling as golden-master fixtures for change 2), and publicly readable per-bot per-match plus aggregate bot stats so bot authors get a self-improvement loop
- Unit, contract (Schemathesis/OpenAPI), and integration tests in CI; structured logs, metrics, and alerts (Prometheus/Grafana)

## Capabilities

### New Capabilities
- `world`: hex-grid world model — axial coordinates, terrain types (land, water, city), ford (crossable water) hexes, and coordinate-computable adjacency
- `world-generator`: seeded world generation — CLI and in-server fallback, JSON definitions, capital placement constraints, ford placement, reachability validation
- `game-loop`: turn lifecycle — timed single-window turns, simultaneous resolution, per-turn RNG seed disclosure, pass and inactive-player defaults, match lifecycle (LOBBY/ACTIVE/FINISHED/CANCELLED), creator start with minimum roster, lobby expiry, parameterized match creation
- `actions`: per-troop actions — look (distance-2 scouting), move (into enemy hex declares attack), defend, retreat, pass; movement constraints; rate limiting; action validity
- `combat`: attack units formed server-side from moves with server-assigned attack_ids, server-side dice rolling, dice-state fetch, index-based assignment, pair resolution, contested-entry (2+ players) and timeout repel rules
- `economy`: troop income by territory, capital spawning, enemy-capital suspension
- `fog-of-war`: visibility and knowledge rules — adjacency-based sight, forget-on-loss, distance-2 scouting for the acting turn
- `api`: REST/JSON OpenAPI surface for bots and the war-room — bot registration, match management (create/start/list/inspect), state, actions, attack units, dice, assignment, map window endpoints (all under /matches/{match_id}); per-match authentication
- `game-mode`: match win conditions — Sudden Death and Domination, elimination rules, draw on mutual annihilation
- `persistence`: PostgreSQL storage of world definitions and per-turn game state — windowed queries, (q, r) indexing, transactional owned-hex counters, match-scoped rows and indexes
- `war-room`: spectator rendering — per-turn refresh, god view, viewport culling and zoom aggregation for 1M+ hex maps
- `observability`: correlated structured logs, SLOs with burn-rate alerts, match replay export, and per-bot per-match plus aggregate bot statistics

### Modified Capabilities
<!-- Greenfield project — no existing capabilities to modify. -->

## Impact

- New Python service (FastAPI + PostgreSQL) deployed to the FreeBSD server; new PostgreSQL schema for worlds, matches, and per-turn state
- New public API surface for bot authors, documented via OpenAPI
- New CI pipeline (lint, unit, contract, integration tests) and observability stack (Prometheus/Grafana)
- Greenfield repo — no existing systems affected
