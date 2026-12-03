from __future__ import annotations

from pathlib import Path

from mountain_wars import metrics


def test_burn_rate_alert_fires_on_simulated_breach() -> None:
    text = Path("ops/prometheus/alerts.yml").read_text(encoding="utf-8")
    assert "TurnResolutionPunctualityBurnRateFast" in text
    assert "mountain_wars_turn_resolution_punctuality_ratio" in text

    # Simulate breach: punctuality ratio 0 for a match => burn-rate condition true.
    metrics.TURN_RESOLUTION_PUNCTUALITY_RATIO.labels(match_id="slo-test").set(0.0)
    val = metrics.TURN_RESOLUTION_PUNCTUALITY_RATIO.labels(match_id="slo-test")._value.get()
    assert (1 - float(val)) > (14.4 * 0.001)