import re

def chunk_pages(pages: list[dict], max_chars: int = 1800, overlap: int = 250) -> list[dict]:
    chunks = []
    for page in pages:
        text = re.sub(r"\s+", " ", page["text"]).strip()
        start = 0
        while start < len(text):
            end = min(start + max_chars, len(text))
            if end < len(text):
                boundary = text.rfind(". ", start, end)
                if boundary > start + int(max_chars * 0.55):
                    end = boundary + 1
            piece = text[start:end].strip()
            if piece:
                chunks.append({"text": piece, "page_number": page["page_number"]})
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return chunks
