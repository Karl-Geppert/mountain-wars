# Mountain Wars

Mountain Wars is a **server-authoritative, online multiplayer strategy game** (Risk-like) played on a **hex grid** with **fog of war**. Players and bots (any language) interact via a **REST/OpenAPI** API. The server runs timed turns, resolves actions and combat, and is the sole source of truth (including dice).

> **Status:** implementation in progress (incremental, test-gated). Core-game-loop specs and draft contract are under `openspec/changes/core-game-loop/`. **M0 (scaffold/CI)**, **M1 (world core)**, and **M2 (persistence & map I/O)** are complete; **M3 (match lifecycle & identity)** is in progress (skeleton). See [`BUILD_PLAN.md`](BUILD_PLAN.md), [`CHANGELOG.md`](CHANGELOG.md), and [`openspec/changes/core-game-loop/tasks.md`](openspec/changes/core-game-loop/tasks.md).

## Vision & key principles

- **Server-authoritative:** server rolls all dice; clients submit **index-based assignments only** (never die values). Seed disclosure supports audit/replay.
- **Deterministic core:** seeded RNG and integer math for replay, property tests, and golden-master checks.
- **Per-troop, turn-based play:** timed turns (default 30s, single window). Actions: `look`, `move`, `defend`, `retreat`, `pass`; fog-of-war (adjacency + scouting).
- **Scales to large maps:** up to **1M+ hexes** — windowed coordinate queries, indexed `(q, r)` lookups, no full-map in-memory loading.
- **Multi-match from day one:** `match_id` scopes API paths, credentials, rate limits, persistence, metrics, and RNG seed chains.
- **North star:** robust, secure, reliable, quick.

## Stack

- **Runtime/API:** Python 3.12+, FastAPI (REST/OpenAPI)
- **Storage:** PostgreSQL
- **Observability:** Prometheus / Grafana
- **Deployment target:** self-hosted on FreeBSD (always-on service)

## Documentation

- **Build plan & progress:** [`BUILD_PLAN.md`](BUILD_PLAN.md)
- **Changelog / build log:** [`CHANGELOG.md`](CHANGELOG.md) — implemented milestones and verification notes
- **Bot/player authoring (WIP):** [`docs/BOT_AUTHORING.md`](docs/BOT_AUTHORING.md) — how to build a client/bot, game mechanics/protocol overview, dice assignment flow; intended to be validated by end-to-end play tests (M8).
- **Observability & operations playbook (WIP):** [`docs/OBSERVABILITY.md`](docs/OBSERVABILITY.md) — what is shown where (metrics/logs/SLOs/alerts/replay/stats/war-room) and runtime runbooks.
- **Canonical specs & contract:** [`openspec/changes/core-game-loop/`](openspec/changes/core-game-loop/) (`design.md`, `specs/`, `openapi.yaml`, `tasks.md`)

## Repository layout

```text
.
├─ README.md
├─ BUILD_PLAN.md                      # Incremental milestones (M0–M10) and testing cadence
├─ CHANGELOG.md                       # Implemented milestones and verification notes
├─ docs/                              # Bot authoring and observability/ops playbooks (WIP)
├─ src/mountain_wars/                 # Server implementation (in progress)
├─ tests/                             # Automated tests
├─ openspec/
│  ├─ config.yaml
│  └─ changes/
│     ├─ core-game-loop/              # Core vertical slice (specs, design, tasks, OpenAPI)
│     ├─ port-sea-lanes/              # Future expansion
│     └─ test-hardening/              # Future hardening
└─ .github/workflows/ci.yml           # Lint, type check, tests
```

## Core game (summary)

Defined and tracked in [`openspec/changes/core-game-loop/`](openspec/changes/core-game-loop/) (see `design.md` for decisions/tradeoffs/TODOs):

- **World:** axial hex grid `(q,r)` in hexagonal bounds radius `R`; terrain `land|water|city`; fords; coordinate-computed adjacency. Seeded, validated generation (capitals, separation, reachability).
- **Match:** 2–4 slots, LOBBY → ACTIVE → FINISHED/CANCELLED, partial start supported (revert unfilled capitals), per-match credentials `(bot,match,slot)`.
- **Turns:** windowed declare/fetch/assign → resolve intents (simultaneous, deterministic sequencing) → income → win/advance; seeded RNG with disclosure.
- **Actions/combat:** per-troop actions, server-rolled dice with index-only injective assignments, deterministic multi-attacker/contested resolution, entrenchment, fog-of-war.
- **Economy/victory (v1):** domination rules, capital income suspension/swap cases, elimination/draw conditions as specified.
- **API/observability:** REST/OpenAPI contract, spectator token (Policy A) with safeguards, replay and bot stats endpoints.

## Planned expansions / hardening

- **Port & sea lanes** ([`port-sea-lanes`](openspec/changes/port-sea-lanes/)): ports, sea crossings, off-map transit.
- **Test hardening** ([`test-hardening`](openspec/changes/test-hardening/)): property/mutation gates, e2e bot tournaments, drift detection.

## Contributing / development

```bash
python -m pip install -e ".[dev]"
python -m ruff check .
python -m mypy src tests
python -m pytest
```

Run the API server (requires `MOUNTAIN_WARS_DATABASE_URL` / `database_url` configured and migrations applied for DB-backed endpoints):

```bash
python -m uvicorn mountain_wars.main:app --reload
```

Generate a world definition (M1 CLI):

```bash
python -m mountain_wars.world.cli --seed 42 --radius 10 --player-count 2 --output world.json
```

## License

TBD.
