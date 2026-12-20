import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.analyze_ragas_report import analyze_report


def test_analyzer_lists_low_scores_and_preserves_judge_reason():
    report = {
        "dataset": "fixture.jsonl",
        "results": [
            {"id": "case-a", "scores": {"answer_correctness": {"score": 0.61, "reason": "Missing detail"}}},
            {"id": "case-b", "scores": {"answer_correctness": {"score": 0.92, "reason": "Complete"}, "faithfulness": {"score": 0.5, "reason": "Unsupported"}}},
        ],
    }
    result = analyze_report(report, threshold=0.7)
    assert result["dataset_cases"] == 2
    assert result["weak_case_count"] == 2
    assert result["weak_cases_by_metric"]["answer_correctness"][0] == {
        "id": "case-a", "score": 0.61, "reason": "Missing detail"
    }
    assert result["weak_cases_by_metric"]["faithfulness"][0]["id"] == "case-b"


def test_analyzer_validates_threshold_and_report_shape():
    with pytest.raises(ValueError, match="threshold"):
        analyze_report({"results": []}, threshold=1.2)
    with pytest.raises(ValueError, match="results"):
        analyze_report({"results": []})
