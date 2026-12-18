from app.api.feedback_analytics import summarize_feedback_counts


def test_feedback_summary_counts_and_helpful_rate():
    assert summarize_feedback_counts({"helpful": 7, "not_helpful": 3}) == {
        "total": 10,
        "helpful": 7,
        "not_helpful": 3,
        "helpful_rate": 0.7,
    }


def test_feedback_summary_empty_window_is_zero_safe():
    assert summarize_feedback_counts({}) == {
        "total": 0,
        "helpful": 0,
        "not_helpful": 0,
        "helpful_rate": 0.0,
    }


def test_feedback_summary_ignores_unknown_rating_in_total():
    assert summarize_feedback_counts({"helpful": 2, "other": 8}) == {
        "total": 2,
        "helpful": 2,
        "not_helpful": 0,
        "helpful_rate": 1.0,
    }
