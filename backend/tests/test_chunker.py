from app.services.chunker import chunk_pages

def test_chunk_pages_preserves_page_number():
    result = chunk_pages([{"page_number": 4, "text": "A sentence. " * 300}], max_chars=300, overlap=30)
    assert result
    assert all(item["page_number"] == 4 for item in result)
