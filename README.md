# Mountain Wars

Mountain Wars is a **server-authoritative, online multiplayer strategy game** (Risk-like) played on a **hex grid** with **fog of war**. Players (and bots in any language) interact via a **REST/OpenAPI** API. The server runs timed turns, resolves actions and combat, and is the sole source of truth (including dice).

> **Status:** specification & design phase — **no implementation code yet**. This repository currently contains OpenSpec change artifacts and a draft API contract for the core game.

## Vision & key principles

- **Server-authoritative:** all dice rolled by the server; clients submit **index-based assignments only** (never die values). Post-turn seed disclosure supports audit/replay.
- **Deterministic core:** seeded RNG and integer math to enable replay, property tests, and golden-master checks.
- **Per-troop, turn-based play:** configurable timed turns (default 30s, single window). Actions include `look`, `move`, `defend`, `retreat`, and `pass`; fog-of-war limits knowledge (adjacency + scouting).
- **Scales to large maps:** designed for maps up to **1M+ hexes** — windowed coordinate queries, indexed `(q, r)` lookups, and no full-map in-memory loading.
- **Multi-match from day one:** `match_id` scopes API paths, credentials, rate limits, persistence, metrics, and RNG seed chains.
- **North star:** robust, secure, reliable, quick.

## Planned stack (per project context)

- **Language/runtime:** Python 3.12+
- **API:** FastAPI (REST/OpenAPI)
- **Storage:** PostgreSQL
- **Observability:** Prometheus / Grafana
- **Deployment target:** self-hosted on FreeBSD (always-on service)

## Current state

- Repository initialized; specs and draft contract captured under `openspec/`.
- **No application code, migrations, or CI pipeline implemented yet.**
- Core mechanics and API shapes have been through playability/spec amendments (initial state, troop IDs, join/lifecycle, resolution pipeline, combat sequencing & entrenchment, spectator access policy, partial-start roster rules, etc.). Some design questions remain open (see below).

## Repository layout

```text
.
├─ README.md
├─ .opencode/                         # OpenSpec workflow commands/skills (tooling)
└─ openspec/
   ├─ config.yaml                     # Project context & conventions
   ├─ changes/
   │  ├─ core-game-loop/              # Primary vertical-slice spec (in progress)
   │  │  ├─ proposal.md
   │  │  ├─ design.md                 # Decisions, tradeoffs, open questions
   │  │  ├─ tasks.md                  # Implementation checklist (0% complete)
   │  │  ├─ openapi.yaml              # Draft REST/OpenAPI contract (with examples)
   │  │  └─ specs/                    # Delta specs by capability
   │  │     ├─ actions/ combat/ economy/ fog-of-war/ game-loop/ game-mode/
   │  │     ├─ api/ persistence/ world/ world-generator/ war-room/ observability/
   │  ├─ port-sea-lanes/              # Future expansion (ports, sea crossings, transit)
   │  └─ test-hardening/              # Future hardening (property/mutation/e2e/drift)
   └─ specs/                          # (reserved for synced/archived main specs)
```

## Core game (spec highlights)

Defined in [`openspec/changes/core-game-loop/`](openspec/changes/core-game-loop/):

- **World:** axial hex grid `(q,r)`; terrain `land|water|city`; fords; coordinate-computed adjacency. Seeded, validated generation (capitals, separation, reachability).
- **Match setup:** 2–4 player slots (capacity), LOBBY → ACTIVE (creator start, >=2 joined) → FINISHED/CANCELLED. Partial start allowed (2b-revert): unfilled-slot capitals revert to non-capital unowned hexes retaining terrain. Each effective player starts with 3 troops on their bound capital.
- **Turns:** windowed declare/fetch/assign → resolve intents (simultaneous from start-of-turn, deterministic sequencing where required) → income → win/advance. Seeded RNG disclosed per turn.
- **Actions:** per-troop (stable `troop_id`), one action/troop/turn — `look` (distance-2 for turn), `move` (attack on enemy hex, merge on friendly), `defend`, `retreat` (to adjacent friendly), `pass`. Intent validation vs start-of-turn with hold-position fallback on invalidation.
- **Combat:** server-rolled dice (1/troop), attacker fetches dice-state and submits injective index pairings; defender wins ties. Pooling per (target, attacker), committed attacks, timeout repel. Multi-attacker/contested cases resolved in **deterministic slot order** (pairwise sequential with cumulative losses for contested entries).
- **Entrenchment:** hex entrenched for controlling player after >3 turns continuous control (T → T+4, incl. initial placement): defending troops get +1 to defense die results, capped at 6 (defense-only); resets on loss of control.
- **Economy & modes:** income 1 troop / 3 occupied hexes (configurable), spawns at capital (suspended if enemy-held). Sudden Death (capture enemy capital) / Domination (last with troops & hexes).
- **API & spectators:** per-match credentials `(bot, match, slot)`; creator-minted per-match spectator token (Policy A) for god-view map window. Draft contract: [`core-game-loop/openapi.yaml`](openspec/changes/core-game-loop/openapi.yaml).

## Planned expansions / hardening

- **Port & sea lanes** ([`port-sea-lanes`](openspec/changes/port-sea-lanes/)): ports, same-body sea crossings, multi-turn off-map transit, capacity, landing/repel rules.
- **Test hardening** ([`test-hardening`](openspec/changes/test-hardening/)): Hypothesis invariants, mutmut gate (>=80%), e2e bot tournaments, OpenAPI diff + golden-master drift detection.

## Open items (next discussions)

- **#4 Map bounds/shape** (axial bounding shape for size N, out-of-bounds/edges, window behavior)
- **#5 Sudden Death capital capture semantics** (edge cases / same-turn interactions)
- **#6 Non-capital `city` terrain meaning** in v1
- **#7 Remaining simultaneous intent conflict edge cases**
- Tuning/ops: rate-limit defaults, starting-stack configurability surface, turn-history/seed surfacing
- Spectator token distribution UX/safeguards; map-window limits & poll guidance

(See `design.md` decisions/open questions for rationale and tradeoffs.)

## Getting started (for contributors/reviewers)

1. Read project context: [`openspec/config.yaml`](openspec/config.yaml)
2. Review the core change: [`proposal.md`](openspec/changes/core-game-loop/proposal.md) → [`design.md`](openspec/changes/core-game-loop/design.md) → capability specs in [`specs/`](openspec/changes/core-game-loop/specs/) → [`openapi.yaml`](openspec/changes/core-game-loop/openapi.yaml)
3. Implementation plan: [`tasks.md`](openspec/changes/core-game-loop/tasks.md) (start at 1.1: project scaffolding)

## License

TBD.
