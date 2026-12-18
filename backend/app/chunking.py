"""Split extracted pages into overlapping chunks. Chunks never cross page boundaries
so page citations stay accurate."""
import re

from .config import settings

_SENT = re.compile(r"(?<=[.!?])\s+|\n{2,}")


def _clean(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pieces(text: str, size: int):
    for s in _SENT.split(text):
        s = s.strip()
        if not s:
            continue
        while len(s) > size:  # hard-split very long unbroken text
            cut = s.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            yield s[:cut].strip()
            s = s[cut:].strip()
        if s:
            yield s


def chunk_text(text, size=None, overlap=None):
    size = size or settings.CHUNK_SIZE
    overlap = settings.CHUNK_OVERLAP if overlap is None else overlap
    overlap = min(overlap, size // 2)
    out, cur, cur_len = [], [], 0
    for piece in _pieces(_clean(text), size):
        if cur and cur_len + len(piece) + 1 > size:
            out.append(" ".join(cur))
            keep, klen = [], 0
            for s in reversed(cur):  # carry trailing sentences as overlap
                if klen + len(s) > overlap:
                    break
                keep.insert(0, s)
                klen += len(s) + 1
            cur, cur_len = keep, klen
        cur.append(piece)
        cur_len += len(piece) + 1
    if cur:
        out.append(" ".join(cur))
    return out


def chunk_pages(pages, size=None, overlap=None):
    """pages: [(page|None, text)] -> [{'page','text'}]"""
    chunks = []
    for page, text in pages:
        for t in chunk_text(text, size, overlap):
            if len(t) >= 20:
                chunks.append({"page": page, "text": t})
    return chunks
