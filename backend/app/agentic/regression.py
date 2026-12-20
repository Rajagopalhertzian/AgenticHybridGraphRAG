from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def flatten_numeric_metrics(value: Any, prefix: str = "") -> dict[str, float]:
    """Flatten nested report metrics into stable dotted metric paths."""
    flattened: dict[str, float] = {}
    if isinstance(value, Mapping):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flattened.update(flatten_numeric_metrics(item, path))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        flattened[prefix] = float(value)
    return flattened


def compare_metric_reports(
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    allowed_drop: float = 0.02,
    higher_is_better: set[str] | None = None,
) -> dict[str, Any]:
    """Compare same-named numeric metrics; report regressions beyond allowed_drop.

    Metrics are assumed higher-is-better unless overridden by exact dotted path.
    Lower-is-better metrics (e.g. latency) can be supplied via higher_is_better.
    """
    if not 0.0 <= allowed_drop <= 1.0:
        raise ValueError("allowed_drop must be between 0 and 1")
    base_metrics = flatten_numeric_metrics(baseline.get("metrics", baseline))
    current_metrics = flatten_numeric_metrics(current.get("metrics", current))
    common = sorted(base_metrics.keys() & current_metrics.keys())
    if not common:
        raise ValueError("No matching numeric metrics found between baseline and current report")

    directions = set(common) if higher_is_better is None else higher_is_better
    comparisons = []
    regressions = []
    for name in common:
        before, after = base_metrics[name], current_metrics[name]
        delta = round(after - before, 6)
        is_higher_better = name in directions
        regressed = (delta < -allowed_drop) if is_higher_better else (delta > allowed_drop)
        item = {
            "metric": name,
            "baseline": before,
            "current": after,
            "delta": delta,
            "direction": "higher_is_better" if is_higher_better else "lower_is_better",
            "regression": regressed,
        }
        comparisons.append(item)
        if regressed:
            regressions.append(item)
    return {
        "compared_metrics": len(comparisons),
        "allowed_drop": allowed_drop,
        "regression_count": len(regressions),
        "passed": not regressions,
        "comparisons": comparisons,
        "regressions": regressions,
    }
