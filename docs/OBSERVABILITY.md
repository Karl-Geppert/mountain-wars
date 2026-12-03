# Observability (Runtime/Operations Playbook)

## Signals and where to find them

- **Prometheus metrics** (`GET /metrics`): turn duration (`mountain_wars_turn_duration_seconds`), action rate (`mountain_wars_actions_submitted_total`), errors (`mountain_wars_errors_total`), timeout/repel counts (`mountain_wars_timeouts_total`, `mountain_wars_repels_total`), SLO gauges (`mountain_wars_turn_resolution_punctuality_ratio`, `mountain_wars_api_latency_slo_ratio`).
- **Structured logs**: JSON logs via structlog. Every log line carries `request_id`; game-related lines carry `match_id` and `turn`. Use `request_id` to trace a request; `match_id`+`turn` to reconstruct turn resolution.
- **Alert rules**: `ops/prometheus/alerts.yml` (TurnResolutionFailures, ServiceDown, SLO burn-rate alerts).
- **Replay/stats**: `GET /matches/{id}/replay` (public, ACTIVE/FINISHED), `GET /matches/{id}/bots/{bot_id}/stats`, `GET /bots/{bot_id}/stats`.
- **War room**: `/war-room` static viewer polls `/matches/{id}/map/window` (spectator token required).

## SLOs

- Turn-resolution punctuality: resolved within 5s of deadline.
- API latency: p99 under 500ms (tracked via request latency SLO ratio gauge).
- Uptime: service `up` target.

Burn-rate alerts are defined in `ops/prometheus/alerts.yml`.

## Runbooks

### Turn-resolution failures
1. Check `TurnResolutionFailures` alert and `mountain_wars_errors_total{kind="turn_resolution_failure"}`.
2. Query logs by `match_id` and `turn`; inspect `turn.resolve.failure` events with same `request_id`.
3. Fetch replay for affected match; verify deterministic inputs (seed, actions, dice).
4. If stuck, inspect match/contest rows in DB; restart service after fix (idempotent resolution paths).

### Latency / SLO burn
1. Check burn-rate alert and `/metrics` latency/punctuality gauges.
2. Inspect DB slow queries, lock contention, and turn resolution duration histogram.
3. Reduce load (rate limits), scale service, or investigate hot match.

### Downtime / recovery
1. Check `ServiceDown`/uptime alert; confirm process and health endpoint `/health`.
2. Restart rc.d service; verify auto-restart and DB connectivity.
3. Restore from Postgres backup if data corruption suspected; validate with smoke tests.

### Spectator-token misuse
1. Check 401/403/429 rates on map-window endpoints by `match_id`.
2. Rotate/reissue spectator token (create new session/token path as configured).
3. Confirm rate limits (1 req/30s sustained, burst 2) and audit logs by request_id.