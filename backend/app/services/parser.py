from pypdf import PdfReader

def parse_pdf(path: str) -> list[dict]:
    reader = PdfReader(path)
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append({"page_number": index, "text": text})
    if not pages:
        raise ValueError("No extractable text found. Scanned PDFs need OCR/LlamaParse integration.")
    return pages
