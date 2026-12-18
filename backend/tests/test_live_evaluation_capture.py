import pytest

from app.agentic.live_evaluation_capture import build_ragas_record


def test_build_ragas_record_maps_answer_and_unique_cited_contexts():
    record = build_ragas_record(
        {
            "id": "case-1",
            "question": "What is hybrid retrieval?",
            "reference": "It combines dense and lexical retrieval.",
        },
        {
            "answer": "It combines dense and lexical retrieval [S1].",
            "citations": [
                {"quote": "Hybrid retrieval combines dense and lexical retrieval."},
                {"quote": "Hybrid retrieval combines dense and lexical retrieval."},
                {"quote": " "},
            ],
        },
    )
    assert record == {
        "id": "case-1",
        "user_input": "What is hybrid retrieval?",
        "response": "It combines dense and lexical retrieval [S1].",
        "retrieved_contexts": ["Hybrid retrieval combines dense and lexical retrieval."],
        "reference": "It combines dense and lexical retrieval.",
    }


@pytest.mark.parametrize(
    "case,response,message",
    [
        ({"id": "", "question": "q", "reference": "r"}, {"answer": "a", "citations": []}, "id"),
        ({"id": "x", "question": "", "reference": "r"}, {"answer": "a", "citations": []}, "question"),
        ({"id": "x", "question": "q", "reference": ""}, {"answer": "a", "citations": []}, "reference"),
        ({"id": "x", "question": "q", "reference": "r"}, {"answer": "a", "citations": []}, "no cited context"),
        ({"id": "x", "question": "q", "reference": "r"}, {"answer": "", "citations": [{"quote": "context"}]}, "answer"),
    ],
)
def test_build_ragas_record_rejects_invalid_or_contextless_rows(case, response, message):
    with pytest.raises(ValueError, match=message):
        build_ragas_record(case, response)
