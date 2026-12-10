from app.services.evaluation_metrics import retrieval_metrics

def test_retrieval_metrics_rank_relevant_chunks():
    scores = retrieval_metrics(["irrelevant", "gold-a", "gold-b"], ["gold-a", "gold-b"], k=3)
    assert scores["precision_at_k"] == 2 / 3
    assert scores["recall_at_k"] == 1.0
    assert scores["mrr_at_k"] == 0.5
    assert 0.68 < scores["ndcg_at_k"] < 0.71

def test_retrieval_metrics_empty_gold_is_not_fake_recall():
    scores = retrieval_metrics(["chunk-a"], [], k=5)
    assert scores["precision_at_k"] == 0.0
    assert scores["recall_at_k"] is None
    assert scores["mrr_at_k"] == 0.0

def test_retrieval_metrics_rejects_invalid_k():
    try:
        retrieval_metrics([], [], k=0)
    except ValueError as exc:
        assert "k must be >= 1" in str(exc)
    else:
        raise AssertionError("k=0 should fail")
