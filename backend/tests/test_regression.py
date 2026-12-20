import pytest

from app.agentic.regression import compare_metric_reports, flatten_numeric_metrics


def test_flatten_metrics_uses_dotted_paths():
    assert flatten_numeric_metrics({"metrics": {"retrieval": {"recall": 0.8}}}) == {
        "metrics.retrieval.recall": 0.8
    }


def test_regression_gate_allows_small_drop_and_detects_large_drop():
    baseline = {"metrics": {"faithfulness": 0.95, "recall": 0.9}}
    current = {"metrics": {"faithfulness": 0.94, "recall": 0.85}}
    result = compare_metric_reports(baseline, current, allowed_drop=0.02)
    assert result["passed"] is False
    assert [item["metric"] for item in result["regressions"]] == ["recall"]


def test_regression_gate_supports_lower_is_better_metrics():
    baseline = {"metrics": {"latency_ms": 100}}
    current = {"metrics": {"latency_ms": 110}}
    result = compare_metric_reports(
        baseline, current, allowed_drop=0.02, higher_is_better=set()
    )
    assert result["passed"] is False


def test_regression_gate_requires_shared_metrics():
    with pytest.raises(ValueError, match="No matching"):
        compare_metric_reports({"metrics": {"a": 1}}, {"metrics": {"b": 1}})
