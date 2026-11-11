## Purpose

Makes the server, matches, and bot performance observable for operators and bot authors.

## ADDED Requirements

### Requirement: Correlated structured logs
Every log line SHALL carry a request_id, and game-related log lines SHALL carry the match_id and turn number.

#### Scenario: Trace a failing turn
- **WHEN** a turn resolution fails in a match
- **THEN** all log lines for that turn share the match_id and turn number, allowing the full turn to be reconstructed

### Requirement: SLO metrics and burn-rate alerts
The server SHALL expose SLO metrics for turn-resolution punctuality (resolution within 5 seconds of the deadline), API latency (p99 under 500 ms), and uptime, and SHALL alert on multi-window burn-rate breaches rather than static thresholds.

#### Scenario: Burn-rate alert
- **WHEN** the resolution-punctuality SLO is breached at a fast burn rate over a 1-hour window
- **THEN** an alert fires naming the SLO, the burn rate, and the affected matches

### Requirement: Match replay export
The server SHALL export a complete match replay via GET /matches/{match_id}/replay containing the initial seed, the world definition reference, per-turn actions, dice results, and the winner/result. The replay endpoint SHALL be **publicly readable** (no bot or spectator credential required) and available for **ACTIVE and FINISHED** matches (for ACTIVE, a snapshot through the latest resolved turn).

#### Scenario: Replay a match
- **WHEN** a client fetches the replay of an ACTIVE or FINISHED match
- **THEN** the replay is sufficient to reconstruct every resolved turn deterministically from the seed (ACTIVE replays include turns resolved so far)

### Requirement: Per-bot per-match stats
The server SHALL expose publicly readable statistics for a bot in an ACTIVE or FINISHED match via GET /matches/{match_id}/bots/{bot_id}/stats, including actions per turn, time-to-submit distribution, timeout count, combat outcomes, and the match result.

#### Scenario: Bot author reviews a match
- **WHEN** a bot author fetches their bot's stats for a match
- **THEN** the response includes actions-per-turn, time-to-submit percentiles, timeout count, attacks won and lost, and the win/loss/draw result

### Requirement: Aggregate bot stats
The server SHALL expose publicly readable aggregate statistics for a bot across matches via GET /bots/{bot_id}/stats, including matches played, win rate, and per-match performance trends, so bot authors can compare bot versions over time.

#### Scenario: Self-improvement loop
- **WHEN** a bot author fetches aggregate stats for their bot after a tournament
- **THEN** the response shows per-match trend data sufficient to compare the performance of different bot versions
