import pytest

from app.agentic.quality_gate import build_quality_gate


def _report(score, *, total=10, failed=0):
    return {
        "total_cases": total,
        "failed_cases": failed,
        "metrics": {"exact_match_accuracy": score},
    }


def test_quality_gate_passes_when_both_suites_meet_threshold():
    report = build_quality_gate(_report(1.0), _report(0.96), min_exact_match_accuracy=0.95)

    assert report["status"] == "passed"
    assert report["gates"]["routing"]["passed"] is True
    assert report["gates"]["guardrails"]["passed"] is True


def test_quality_gate_fails_if_either_suite_is_below_threshold():
    report = build_quality_gate(_report(1.0), _report(0.90), min_exact_match_accuracy=0.95)

    assert report["status"] == "failed"
    assert report["gates"]["routing"]["passed"] is True
    assert report["gates"]["guardrails"]["passed"] is False


@pytest.mark.parametrize("threshold", [-0.01, 1.01])
def test_quality_gate_rejects_out_of_range_threshold(threshold):
    with pytest.raises(ValueError, match="between 0 and 1"):
        build_quality_gate(_report(1.0), _report(1.0), min_exact_match_accuracy=threshold)


@pytest.mark.parametrize("score", [-0.01, 1.01])
def test_quality_gate_rejects_out_of_range_accuracy_score(score):
    with pytest.raises(ValueError, match="exact_match_accuracy must be between 0 and 1"):
        build_quality_gate(_report(score), _report(1.0))


def test_quality_gate_rejects_missing_score():
    report = {"total_cases": 3, "metrics": {}}

    with pytest.raises(ValueError, match="missing numeric exact_match_accuracy"):
        build_quality_gate(report, _report(1.0))


def test_quality_gate_rejects_empty_evaluation_suite():
    with pytest.raises(ValueError, match="positive total_cases"):
        build_quality_gate(_report(1.0, total=0), _report(1.0))
