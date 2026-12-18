"""One revision note per source document. Large books use chunked, hierarchical summarisation."""
import logging

from . import db, llm
from .errors import AppError

log = logging.getLogger("studygen.notes")

SINGLE_LIMIT = 14000   # characters sent in one call
SEGMENT_CHARS = 9000   # characters per map call
MAX_SEGMENTS = 12      # bound on provider calls for huge textbooks (evenly sampled)
MIN_CHARS = 300

NOTE_SYSTEM = """You create concise revision notes for students from the provided document text only.
Reply with ONLY JSON: {"title": str, "summary": str (3-5 sentences), "definitions": [{"term": str, "meaning": str}],
"key_concepts": [str], "important_facts": [str]}. Max 8 definitions, 10 key concepts, 10 facts. Do not invent information."""

MAP_SYSTEM = """Summarise this part of a document for later revision. Reply with ONLY JSON:
{"summary": str (max 120 words), "terms": [{"term": str, "meaning": str}], "facts": [str]} (max 6 terms, 6 facts). Use only the text."""


def _clean_list(v, limit):
    return [str(x).strip() for x in (v or []) if str(x).strip()][:limit] if isinstance(v, list) else []


def _normalise(data, filename):
    defs = []
    for d in data.get("definitions") or []:
        if isinstance(d, dict) and str(d.get("term", "")).strip() and str(d.get("meaning", "")).strip():
            defs.append({"term": str(d["term"]).strip(), "meaning": str(d["meaning"]).strip()})
    note = {
        "title": str(data.get("title") or filename).strip()[:120],
        "summary": str(data.get("summary") or "").strip(),
        "definitions": defs[:8],
        "key_concepts": _clean_list(data.get("key_concepts"), 10),
        "important_facts": _clean_list(data.get("important_facts"), 10),
    }
    if not note["summary"] and not note["key_concepts"]:
        raise llm.LLMError(502, "The AI returned empty notes. Please try again.", "bad_output")
    return note


def _segments(texts):
    """Group ordered chunk texts into <= MAX_SEGMENTS segments, evenly sampled for huge books."""
    segs, cur, size = [], [], 0
    for t in texts:
        if cur and size + len(t) > SEGMENT_CHARS:
            segs.append(cur)
            cur, size = [], 0
        cur.append(t)
        size += len(t)
    if cur:
        segs.append(cur)
    if len(segs) > MAX_SEGMENTS:
        step = len(segs) / MAX_SEGMENTS
        segs = [segs[int(i * step)] for i in range(MAX_SEGMENTS)]
    return segs


def build_note(filename, texts):
    total = sum(len(t) for t in texts)
    if total < MIN_CHARS:
        raise AppError(422, "This document is too short to make useful revision notes.", "too_short")
    if total <= SINGLE_LIMIT:
        body = "\n\n".join(texts)
        data = llm.complete_json([{"role": "system", "content": NOTE_SYSTEM},
                                  {"role": "user", "content": f"Document: {filename}\n\n{body}"}], max_tokens=2500)
        return _normalise(data, filename)
    partials = []
    for seg in _segments(texts):
        part = llm.complete_json([{"role": "system", "content": MAP_SYSTEM},
                                  {"role": "user", "content": "\n\n".join(seg)}], max_tokens=1200)
        partials.append(part)
    combined = []
    for i, p in enumerate(partials, 1):
        terms = "; ".join(f"{t.get('term')}: {t.get('meaning')}" for t in (p.get("terms") or []) if isinstance(t, dict))
        facts = " ".join(str(f) for f in (p.get("facts") or []))
        combined.append(f"Part {i}: {p.get('summary', '')}\nTerms: {terms}\nFacts: {facts}")
    data = llm.complete_json([{"role": "system", "content": NOTE_SYSTEM},
                              {"role": "user", "content": f"Document: {filename}\nThese are summaries of consecutive parts of the document.\n\n" + "\n\n".join(combined)}],
                             max_tokens=2500)
    return _normalise(data, filename)


def start(user_id, source_row):
    """Create/refresh the single note row for a source and mark it generating (no duplicates)."""
    if source_row["status"] != "ready":
        raise AppError(400, "This source is not ready. Wait for processing or retry it first.", "source_not_ready")
    t = db.now()
    with db.conn() as c:
        c.execute(
            "INSERT INTO revision_notes(source_id,notebook_id,user_id,status,error,updated_at) VALUES(?,?,?,'generating',NULL,?) "
            "ON CONFLICT(source_id) DO UPDATE SET status='generating', error=NULL, updated_at=excluded.updated_at",
            (source_row["id"], source_row["notebook_id"], user_id, t),
        )


def generate(source_id):
    """Background job. On failure the previous note content is kept."""
    try:
        src = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
        if not src:
            return
        texts = [r["text"] for r in db.all_("SELECT text FROM chunks WHERE source_id=? ORDER BY idx", (source_id,))]
        note = build_note(src["filename"], texts)
        db.run("UPDATE revision_notes SET status='ready', error=NULL, content=?, updated_at=? WHERE source_id=?",
               (db.jdump(note), db.now(), source_id))
        db.run("INSERT INTO activity(user_id,kind,notebook_id,meta,created_at) VALUES(?,?,?,?,?)",
               (src["user_id"], "note_generated", src["notebook_id"], db.jdump({"source_id": source_id}), db.now()))
    except AppError as e:
        db.run("UPDATE revision_notes SET status='failed', error=?, updated_at=? WHERE source_id=?", (e.message, db.now(), source_id))
    except Exception:
        log.exception("note generation crashed source=%s", source_id)
        db.run("UPDATE revision_notes SET status='failed', error=?, updated_at=? WHERE source_id=?",
               ("Note generation failed unexpectedly. Please try again.", db.now(), source_id))


def list_for_notebook(user_id, nid):
    rows = db.all_(
        "SELECT s.id AS source_id, s.filename, s.status AS source_status, r.status, r.error, r.content, r.updated_at "
        "FROM sources s LEFT JOIN revision_notes r ON r.source_id=s.id WHERE s.notebook_id=? AND s.user_id=? ORDER BY s.id",
        (nid, user_id),
    )
    return [{"source_id": r["source_id"], "filename": r["filename"], "source_status": r["source_status"],
             "status": r["status"], "error": r["error"], "note": db.jload(r["content"]), "updated_at": r["updated_at"]}
            for r in rows]
