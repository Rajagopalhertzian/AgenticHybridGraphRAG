import json

import pytest

from app.agentic.ragas_evaluation import load_ragas_dataset


def test_load_curated_dataset():
    from pathlib import Path

    dataset = Path(__file__).resolve().parents[1] / "evaluation" / "golden_ragas.jsonl"
    rows = load_ragas_dataset(dataset)
    assert len(rows) == 3
    assert all(set(row) == {"id", "user_input", "response", "retrieved_contexts", "reference"} for row in rows)


@pytest.mark.parametrize("row, message", [
    ({"id": "x", "user_input": "Q", "response": "A", "retrieved_contexts": [], "reference": "R"},
     "retrieved_contexts must not be empty"),
    ({"id": "x", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"]},
     "Missing required fields"),
])
def test_dataset_rejects_invalid_rows(tmp_path, row, message):
    path = tmp_path / "invalid.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_ragas_dataset(path)


def test_dataset_rejects_duplicate_ids(tmp_path):
    row = {"id": "x", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"], "reference": "R"}
    path = tmp_path / "duplicate.jsonl"
    path.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_ragas_dataset(path)


def test_dataset_rejects_malformed_json(tmp_path):
    path = tmp_path / "malformed.jsonl"
    path.write_text("{oops}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid JSONL"):
        load_ragas_dataset(path)


def test_dataset_rejects_unknown_fields(tmp_path):
    row = {"id": "x", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"], "reference": "R", "retrieved_context": "typo"}
    path = tmp_path / "unknown.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown fields.*retrieved_context"):
        load_ragas_dataset(path)


def test_dataset_rejects_multiple_unknown_fields_deterministically(tmp_path):
    row = {"id": "x", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"], "reference": "R", "z_extra": 1, "a_extra": 2}
    path = tmp_path / "unknown_multiple.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown fields.*a_extra, z_extra"):
        load_ragas_dataset(path)


def test_dataset_normalizes_case_ids(tmp_path):
    row = {"id": " case-1 ", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"], "reference": "R"}
    path = tmp_path / "normalized.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    assert load_ragas_dataset(path)[0]["id"] == "case-1"


def test_dataset_rejects_ids_duplicate_after_normalization(tmp_path):
    row = {"id": "case-1", "user_input": "Q", "response": "A", "retrieved_contexts": ["ctx"], "reference": "R"}
    spaced_row = {**row, "id": " case-1 "}
    path = tmp_path / "normalized-duplicate.jsonl"
    path.write_text(json.dumps(row) + "\n" + json.dumps(spaced_row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_ragas_dataset(path)
