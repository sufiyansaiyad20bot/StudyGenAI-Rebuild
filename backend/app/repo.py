"""Data access with per-user ownership checks. Foreign rows return 404, never 403."""
import logging

from . import bm25, db, embeddings, vectorstore
from .config import settings
from .errors import AppError, not_found

log = logging.getLogger("studygen.repo")


# ---------- ownership ----------
def get_notebook(user_id, nid):
    row = db.one("SELECT * FROM notebooks WHERE id=? AND user_id=?", (nid, user_id))
    if not row:
        raise not_found("Notebook")
    return row


def get_source(user_id, sid):
    row = db.one("SELECT * FROM sources WHERE id=? AND user_id=?", (sid, user_id))
    if not row:
        raise not_found("Source")
    return row


def validate_source_ids(user_id, nid, source_ids, require_ready=True):
    """Returns the cleaned list of source ids that belong to this user's notebook."""
    get_notebook(user_id, nid)
    if source_ids is None:
        rows = db.all_("SELECT id FROM sources WHERE notebook_id=? AND user_id=? AND status='ready'", (nid, user_id))
        ids = [r["id"] for r in rows]
    else:
        ids = []
        for sid in dict.fromkeys(int(s) for s in source_ids):
            r = db.one("SELECT id, status FROM sources WHERE id=? AND notebook_id=? AND user_id=?", (sid, nid, user_id))
            if not r:
                raise not_found("Source")
            if require_ready and r["status"] != "ready":
                raise AppError(400, "One of the selected sources is not ready yet.", "source_not_ready")
            ids.append(sid)
    if not ids:
        raise AppError(400, "Select at least one ready source first (add one in the Sources tab).", "no_sources")
    return ids


# ---------- notebooks ----------
def source_public(r):
    return {
        "id": r["id"], "notebook_id": r["notebook_id"], "filename": r["filename"], "ext": r["ext"],
        "size_bytes": r["size_bytes"], "status": r["status"], "error": r["error"],
        "page_count": r["page_count"], "chunk_count": r["chunk_count"], "char_count": r["char_count"],
        "created_at": r["created_at"], "processed_at": r["processed_at"],
        "needs_reindex": bool(r["needs_reindex"]),
    }


def list_sources(user_id, nid):
    get_notebook(user_id, nid)
    rows = db.all_(
        "SELECT * FROM sources WHERE notebook_id=? AND user_id=? ORDER BY id",
        (nid, user_id),
    )
    return [source_public(r) for r in rows]


def _model_mismatch(tag):
    e = embeddings.embedder  # only flag when the local model is loaded and the file was indexed differently
    return e.available() and tag != e.tag()


def list_notebooks(user_id):
    rows = db.all_(
        """SELECT n.*,
          (SELECT COUNT(*) FROM sources s WHERE s.notebook_id=n.id) AS source_count,
          (SELECT COUNT(*) FROM sources s WHERE s.notebook_id=n.id AND s.status='ready') AS ready_count,
          (SELECT COUNT(*) FROM messages m WHERE m.notebook_id=n.id AND m.role='user') AS question_count,
          (SELECT COUNT(*) FROM revision_notes r WHERE r.notebook_id=n.id AND r.status='ready') AS note_count
        FROM notebooks n WHERE n.user_id=? ORDER BY n.updated_at DESC, n.id DESC""",
        (user_id,),
    )
    return [dict(r) for r in rows]


def create_notebook(user_id, title, color=0):
    title = (title or "").strip()
    if not title:
        raise AppError(400, "Give your notebook a name.")
    t = db.now()
    nid = db.run(
        "INSERT INTO notebooks(user_id,title,color,created_at,updated_at) VALUES(?,?,?,?,?)",
        (user_id, title[:80], int(color) % 6, t, t),
    )
    log_activity(user_id, "notebook_created", nid)
    return dict(get_notebook(user_id, nid))


def rename_notebook(user_id, nid, title):
    get_notebook(user_id, nid)
    title = (title or "").strip()
    if not title:
        raise AppError(400, "Notebook name cannot be empty.")
    db.run("UPDATE notebooks SET title=?, updated_at=? WHERE id=?", (title[:80], db.now(), nid))
    return dict(get_notebook(user_id, nid))


def touch_notebook(nid):
    db.run("UPDATE notebooks SET updated_at=? WHERE id=?", (db.now(), nid))


def delete_source_files(source_row):
    vectorstore.drop_source(source_row["id"])
    bm25.drop(source_row["id"])
    try:
        (settings.uploads_dir / source_row["stored_name"]).unlink(missing_ok=True)
    except OSError:
        log.warning("could not delete upload file %s", source_row["stored_name"])


def delete_source(user_id, sid):
    row = get_source(user_id, sid)
    db.run("DELETE FROM sources WHERE id=?", (sid,))  # cascades chunks + revision note
    delete_source_files(row)
    touch_notebook(row["notebook_id"])


def delete_notebook(user_id, nid):
    get_notebook(user_id, nid)
    srcs = db.all_("SELECT * FROM sources WHERE notebook_id=?", (nid,))
    db.run("DELETE FROM notebooks WHERE id=?", (nid,))  # cascades everything inside
    for s in srcs:
        delete_source_files(s)


# ---------- messages ----------
def message_public(r):
    meta = db.jload(r["meta"], {}) or {}
    return {
        "id": r["id"], "role": r["role"], "content": r["content"], "created_at": r["created_at"],
        "evidence": meta.get("evidence", []), "follow_ups": meta.get("follow_ups", []),
        "enough_evidence": meta.get("enough_evidence"),
    }


def list_messages(user_id, nid):
    get_notebook(user_id, nid)
    rows = db.all_("SELECT * FROM messages WHERE notebook_id=? AND user_id=? ORDER BY id", (nid, user_id))
    return [message_public(r) for r in rows]


def get_message(user_id, mid):
    r = db.one("SELECT * FROM messages WHERE id=? AND user_id=?", (mid, user_id))
    if not r:
        raise not_found("Message")
    return r


def delete_message(user_id, mid):
    r = get_message(user_id, mid)
    with db.conn() as c:
        c.execute("DELETE FROM messages WHERE id=?", (mid,))
        if r["role"] == "user":  # remove the answer that belonged to this question
            nxt = c.execute(
                "SELECT id, role FROM messages WHERE notebook_id=? AND id>? ORDER BY id LIMIT 1",
                (r["notebook_id"], mid),
            ).fetchone()
            if nxt and nxt["role"] == "assistant":
                c.execute("DELETE FROM messages WHERE id=?", (nxt["id"],))


# ---------- activity & analytics ----------
def log_activity(user_id, kind, notebook_id=None, meta=None):
    db.run(
        "INSERT INTO activity(user_id,kind,notebook_id,meta,created_at) VALUES(?,?,?,?,?)",
        (user_id, kind, notebook_id, db.jdump(meta or {}), db.now()),
    )
