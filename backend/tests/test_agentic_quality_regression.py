import pytest

from app.agentic.quality_gate import build_quality_gate


def _report(score, *, total=5, failed=0):
    return {
        "total_cases": total,
        "failed_cases": failed,
        "metrics": {"exact_match_accuracy": score},
    }


@pytest.mark.parametrize("score", [0.0, 0.9499])
def test_quality_gate_rejects_below_threshold(score):
    report = build_quality_gate(
        _report(1.0), _report(score), min_exact_match_accuracy=0.95
    )
    assert report["status"] == "failed"
    assert report["gates"]["guardrails"]["passed"] is False


@pytest.mark.parametrize("score", [0.95, 1.0])
def test_quality_gate_accepts_threshold_boundary_and_above(score):
    report = build_quality_gate(
        _report(score), _report(0.95), min_exact_match_accuracy=0.95
    )
    assert report["status"] == "passed"


def test_quality_gate_rejects_reports_with_failed_cases_even_if_score_is_high():
    report = build_quality_gate(
        _report(1.0, failed=1), _report(1.0), min_exact_match_accuracy=0.95
    )
    assert report["status"] == "failed"


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_quality_gate_rejects_non_finite_metric_scores(score):
    with pytest.raises(ValueError, match="numeric exact_match_accuracy"):
        build_quality_gate(_report(score), _report(1.0))


def test_quality_gate_rejects_negative_failed_case_count():
    with pytest.raises(ValueError):
        build_quality_gate(
            _report(1.0, failed=-1), _report(1.0), min_exact_match_accuracy=0.95
        )
