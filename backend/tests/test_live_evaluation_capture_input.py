import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from capture_live_ragas import read_cases


def write_jsonl(tmp_path, rows):
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


def valid_case(**overrides):
    row = {"id": "case-1", "question": "question", "reference": "reviewed answer"}
    row.update(overrides)
    return row


def test_read_cases_normalizes_ids_and_document_ids(tmp_path):
    cases = read_cases(write_jsonl(tmp_path, [valid_case(id=" case-1 ", document_ids=[" doc-a "])]))
    assert cases[0]["id"] == "case-1"
    assert cases[0]["document_ids"] == ["doc-a"]


@pytest.mark.parametrize(
    "rows,message",
    [
        ([valid_case(id="case-1"), valid_case(id=" case-1 ")], "unique"),
        ([valid_case(document_ids=[])], "document_ids"),
        ([valid_case(document_ids=["doc-a", "doc-a"])], "document_ids"),
        ([valid_case(document_ids=["doc-a", " doc-a "])], "document_ids"),
        ([valid_case(document_ids=["  "])], "document_ids"),
        ([valid_case(document_ids="doc-a")], "document_ids"),
    ],
)
def test_read_cases_rejects_invalid_identifiers_before_capture(tmp_path, rows, message):
    with pytest.raises(ValueError, match=message):
        read_cases(write_jsonl(tmp_path, rows))
