"""Prometheus metrics for Mountain Wars (task 11.1)."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

TURN_DURATION_SECONDS = Histogram(
    "mountain_wars_turn_duration_seconds",
    "Time spent resolving a turn",
    ["match_id"],
)
ACTIONS_SUBMITTED_TOTAL = Counter(
    "mountain_wars_actions_submitted_total",
    "Total actions submitted",
    ["match_id"],
)
ERRORS_TOTAL = Counter(
    "mountain_wars_errors_total",
    "Total API/service errors",
    ["match_id", "kind"],
)
TIMEOUTS_TOTAL = Counter(
    "mountain_wars_timeouts_total",
    "Total timeout/forfeit events",
    ["match_id", "kind"],
)
REPELS_TOTAL = Counter(
    "mountain_wars_repels_total",
    "Total repel events",
    ["match_id"],
)

TURN_RESOLUTION_PUNCTUALITY_RATIO = Gauge(
    "mountain_wars_turn_resolution_punctuality_ratio",
    "1 when last turn resolved within 5s of deadline, else 0",
    ["match_id"],
)
API_LATENCY_SLO_RATIO = Gauge(
    "mountain_wars_api_latency_slo_ratio",
    "1 when last API request completed under 500ms, else 0",
)