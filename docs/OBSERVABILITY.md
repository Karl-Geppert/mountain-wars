# Observability & Operations Playbook

> Status: **scaffold/WIP** (implementation planned M10 / tasks 11.x, 13.x). This document defines **what is shown where** and runtime playbooks for operating Mountain Wars. Source of truth for requirements: `openspec/changes/core-game-loop/specs/observability/spec.md`, `design.md` (Decision 19), and `tasks.md` (11.1–11.7, 13.1–13.3).

## Signals at a glance (what to look where)

| Concern | Where to look | Key signals / fields |
|---|---|---|
| Service/API health & latency | **Prometheus/Grafana** (`/metrics`) | Request rate/errors, **API p99 < 500ms** SLO, uptime, per-`match_id` labels/rate-limit isolation |
| Turn engine health | **Prometheus/Grafana** | Turn duration, resolution punctuality (**within 5s of deadline** SLO), action rate, timeout/repel counts, resolution failures |
| SLO burn-rate alerts | **Alerting (multi-window burn rate)** | Punctuality, latency, uptime burn-rate breaches (not static thresholds) |
| Debugging a request/turn | **Structured logs** | `request_id` on every line; `match_id` and `turn` on game/turn lines (correlate all lines for a failing turn) |
| Match reconstruction/audit | **Replay endpoint** | `GET /matches/{match_id}/replay` (public; ACTIVE snapshot or FINISHED): seed/world ref/per-turn actions/dice/results/winner |
| Bot performance & self-improvement | **Stats endpoints** | `GET /matches/{match_id}/bots/{bot_id}/stats`, `GET /bots/{bot_id}/stats` (public): actions/turn, time-to-submit percentiles, timeouts, combat outcomes, trends |
| Live spectator view | **War-room** (M9) | God-view windowed map via spectator token (Policy A), polled >=30s within window/rate bounds |

## Structured logging (planned)

- **Correlation:** every log line includes `request_id`; game-domain lines include `match_id` and `turn` so a failing/resolving turn can be traced end-to-end.
- **Format:** structured (e.g. JSON) suitable for aggregation/search. Include event names, outcomes, error codes, and timing where relevant (e.g. turn resolution, action intake, authz decisions) without logging secrets/credentials.

## Metrics & SLOs (planned)

- **Core metrics:** turn duration, action rate, errors, timeout/repel counts; labeled/scoped by `match_id` to preserve per-match isolation.
- **SLOs:** resolution punctuality within 5s of deadline; API p99 under 500ms; uptime. Alert on **multi-window burn rates**.
- Expose Prometheus-compatible metrics endpoint and validate with tests (e.g. metric recorded on resolved turn, alert on simulated breach/failure).

## Replay & bot stats (planned/contracted)

- **Replay:** deterministic reconstruction source (seed + transcript/actions + dice results). Public for ACTIVE (snapshot through latest resolved turn) and FINISHED.
- **Stats:** per-match and aggregate bot statistics for bot-author comparison and ops insight into timeouts/combats.

## Runtime playbooks (initial)

### Turn resolution failure or stall
1. Check **alerts/logs** for resolution failures; gather `match_id`, `turn`, `request_id` from correlated logs.
2. Inspect **metrics**: turn duration/punctuality, timeout/repel spikes, error rates for the match.
3. Fetch **replay/state** snapshot for the match to understand last resolved turn and inputs.
4. If stalled matches or AFK behavior: confirm default/timeout rules (inactive holds, unassigned attacks repelled) and whether resolution advanced; escalate to service restart/recovery if process unhealthy (see deployment).

### Elevated latency / p99 breach
1. Review **burn-rate alerts** and API latency metrics (overall and by endpoint/match load).
2. Correlate with action rates, window sizes (spectator/bot), and DB/query behavior; verify rate limits and window bounds enforced.
3. Identify hot matches/endpoints via labels and sample `request_id` traces in logs.

### Service downtime / restart
1. Confirm via uptime alerts and health checks.
2. Restart via FreeBSD rc.d service (auto-restart configured per deployment tasks); verify service and DB connectivity.
3. Validate match recovery: persisted turn deltas/state/tenure/capitals/troops resume from last persisted turn (per persistence guarantees).
4. Check backups/restore procedures if data integrity suspected.

### Suspected spectator-token misuse
1. Review **audit log entries** for spectator token mint/retrieve/rotate (match_id, actor/creator, timestamp).
2. Rotate token if needed (creator action per Policy A); tokens are observer-only and must not be shared with participants/bots.

## Deployment & ops notes (planned)

- FreeBSD rc.d service with auto-restart; automated Postgres backups, dynamic DNS, firewall/SSH hardening; uptime alerting and verified backup restore (tasks 13.1–13.3).
- Keep playbooks updated as M10/M13 implementation lands and dashboards/alert rules are finalized.
