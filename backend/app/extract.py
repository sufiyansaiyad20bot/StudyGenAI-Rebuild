"""Text extraction for PDF / DOCX / TXT. Returns a list of (page_number_or_None, text)."""
import zipfile
from pathlib import Path

from .errors import AppError

SUPPORTED = {"pdf", "docx", "txt"}
MIN_CHARS = 30


class ExtractionError(AppError):
    def __init__(self, message):
        super().__init__(422, message, "extraction_failed")


def _pdf(path: Path):
    from pypdf import PdfReader

    try:
        with open(path, "rb") as f:
            if not f.read(5).startswith(b"%PDF"):
                raise ExtractionError("This file is not a valid PDF.")
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                raise ExtractionError("This PDF is password-protected. Remove the password and upload it again.")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            if text.strip():
                pages.append((i, text))
        total_pages = len(reader.pages)
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError("This PDF is corrupted or could not be read.")
    if sum(len(t.strip()) for _, t in pages) < MIN_CHARS:
        raise ExtractionError(
            "No selectable text was found. This looks like a scanned PDF (images of pages). "
            "OCR is not included in this version - use an OCR tool to make the PDF searchable, then upload it again."
        )
    return pages, total_pages


def _docx(path: Path):
    import docx

    try:
        if not zipfile.is_zipfile(path):
            raise ExtractionError("This file is not a valid DOCX document.")
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for table in d.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError("This DOCX file is corrupted or could not be read.")
    text = "\n\n".join(parts)
    if len(text.strip()) < MIN_CHARS:
        raise ExtractionError("This document contains no readable text.")
    return [(None, text)], 0


def _txt(path: Path):
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ExtractionError("This file looks binary, not plain text.")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if len(text.strip()) < MIN_CHARS:
        raise ExtractionError("This text file is empty or too short to use.")
    return [(None, text)], 0


def extract(path: Path, ext: str):
    """Returns (pages, page_count). pages = [(page_no|None, text)]."""
    ext = ext.lower().lstrip(".")
    if ext not in SUPPORTED:
        raise ExtractionError("Unsupported file type. Use PDF, DOCX or TXT.")
    return {"pdf": _pdf, "docx": _docx, "txt": _txt}[ext](Path(path))
