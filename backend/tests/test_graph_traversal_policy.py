import pytest

from app.services.graph_traversal_policy import (
    bounded_depth,
    bounded_limit,
    normalize_document_filter,
    normalize_entity_terms,
)


@pytest.mark.parametrize(("raw", "expected"), [
    (1, 1), (2, 2), (3, 3), (0, 1), (-4, 1), (99, 3),
    (None, 2), ("bad", 2), (True, 2),
])
def test_graph_depth_is_bounded(raw, expected):
    assert bounded_depth(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    (1, 1), (20, 20), (50, 50), (0, 1), (-5, 1), (1000, 50),
    (None, 20), ("invalid", 20), (True, 20),
])
def test_graph_result_limit_is_bounded(raw, expected):
    assert bounded_limit(raw) == expected


def test_entity_terms_normalize_and_deduplicate_without_fuzzy_matching():
    assert normalize_entity_terms(["  OpenAI  ", "OPENAI", "Open-AI", None]) == [
        "openai", "open-ai"
    ]


def test_empty_or_invalid_entity_terms_disable_filter():
    assert normalize_entity_terms([]) is None
    assert normalize_entity_terms("OpenAI") is None
    assert normalize_entity_terms([None, "!!!"]) is None


def test_entity_terms_are_bounded():
    assert len(normalize_entity_terms([f"Entity {i}" for i in range(50)])) == 10


def test_document_filter_rejects_non_list_and_bounds_ids():
    assert normalize_document_filter("doc-1") == []
    assert normalize_document_filter(None) is None
    assert normalize_document_filter(["doc-1", "doc-1", None, "doc-2"]) == [
        "doc-1", "doc-2"
    ]
    assert len(normalize_document_filter([f"doc-{i}" for i in range(600)])) == 500
