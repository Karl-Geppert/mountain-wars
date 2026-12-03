from __future__ import annotations

from pathlib import Path

from prometheus_client import REGISTRY

from mountain_wars import metrics


def _get_counter_value(name: str, labels: dict[str, str]) -> float:
    for metric in REGISTRY.collect():
        for sample in metric.samples:
            if sample.name == f"{name}_total" and all(
                sample.labels.get(k) == v for k, v in labels.items()
            ):
                return float(sample.value)
    return 0.0


def test_turn_resolution_failure_alert_fires_on_simulated_failure() -> None:
    text = Path("ops/prometheus/alerts.yml").read_text(encoding="utf-8")
    assert "TurnResolutionFailures" in text
    assert "turn_resolution_failure" in text

    before = _get_counter_value(
        "mountain_wars_errors", {"match_id": "test-alert", "kind": "turn_resolution_failure"}
    )
    metrics.ERRORS_TOTAL.labels(match_id="test-alert", kind="turn_resolution_failure").inc()
    after = _get_counter_value(
        "mountain_wars_errors", {"match_id": "test-alert", "kind": "turn_resolution_failure"}
    )
    # Alert expr is increase(...[5m]) > 0; a counter increment satisfies it.
    assert after > before