def test_ragas_v04_metric_imports():
    from ragas.metrics.collections import (
        Faithfulness, AnswerRelevancy, ContextPrecision, ContextRecall,
        AnswerCorrectness, NoiseSensitivity,
    )
    from ragas.embeddings.base import BaseRagasEmbeddings
    assert all(metric is not None for metric in (
        Faithfulness, AnswerRelevancy, ContextPrecision, ContextRecall,
        AnswerCorrectness, NoiseSensitivity, BaseRagasEmbeddings,
    ))
