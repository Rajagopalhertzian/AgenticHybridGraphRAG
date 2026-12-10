from app.agentic.evidence import validate_citation_labels

def test_keeps_only_citations_returned_by_retrieval():
    answer, invalid = validate_citation_labels("Fact [S1], claim [G1], fake [S9].", {"S1", "G1"})
    assert "[S1]" in answer and "[G1]" in answer
    assert "[S9]" not in answer
    assert invalid == ["S9"]

def test_does_not_invent_citations_when_no_evidence_exists():
    answer, invalid = validate_citation_labels("Unsupported claim [S1].", set())
    assert "[S1]" not in answer and invalid == ["S1"]
