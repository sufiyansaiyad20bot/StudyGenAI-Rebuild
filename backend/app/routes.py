import hashlib
import json
import logging
import threading
import time
import uuid
from typing import Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import db, embeddings, extract, llm, notes, pipeline, progress, quiz, rag, repo, security, study, vectorstore
from .config import settings
from .errors import AppError, not_found

log = logging.getLogger("studygen.routes")
router = APIRouter(prefix="/api")

LEVELS = ("beginner", "intermediate", "advanced")
ROBOT_MODES = ("full", "quiet", "off")
_login_fails: Dict[str, list] = {}
_chat_busy = set()
_chat_lock = threading.Lock()


# ---------- auth dependency ----------
def current_user(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError(401, "Please sign in to continue.", "session_expired")
    uid = security.decode_token(authorization.split(" ", 1)[1].strip())
    user = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not user:
        raise AppError(401, "Your account no longer exists. Please sign in again.", "session_expired")
    return user


def user_public(u):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "level": u["level"],
            "robot_mode": u["robot_mode"], "created_at": u["created_at"]}


# ---------- health ----------
@router.get("/health")
def health():
    e = embeddings.embedder
    return {
        "status": "ok",
        "llm_configured": llm.is_configured(),
        "embedding_model": settings.EMBED_MODEL,
        "embedding_state": e.state,  # idle | loading | ready | unavailable
        "embedding_error": e.error if e.state == "unavailable" else "",
        "retrieval": "hybrid (keyword + local vectors)" if e.available() else "keyword only (local model not loaded)",
        "vector_backend": vectorstore.backend_name(),
        "max_notebook_mb": settings.MAX_NOTEBOOK_MB,
        "max_file_mb": settings.MAX_FILE_MB,
    }


@router.post("/warmup")
def warmup():
    """Pre-load the local embedding model so the first document upload is instant."""
    e = embeddings.embedder
    if e.state == "idle":
        e.start_background_load()
    return {"state": e.state, "available": e.available()}


# ---------- auth ----------
class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=128)
    level: str = "beginner"


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=128)


class ProfileIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    level: Optional[str] = None
    robot_mode: Optional[str] = None


@router.post("/auth/register")
def register(body: RegisterIn):
    email = body.email.strip().lower()
    if not security.EMAIL_RE.match(email):
        raise AppError(400, "Enter a valid email address.")
    if body.level not in LEVELS:
        raise AppError(400, "Choose a valid learning level.")
    if not body.name.strip():
        raise AppError(400, "Enter your name.")
    if db.one("SELECT 1 FROM users WHERE email=?", (email,)):
        raise AppError(409, "An account with this email already exists. Try signing in.", "email_taken")
    uid = db.run(
        "INSERT INTO users(email,name,password_hash,level,created_at) VALUES(?,?,?,?,?)",
        (email, body.name.strip(), security.hash_password(body.password), body.level, db.now()),
    )
    user = db.one("SELECT * FROM users WHERE id=?", (uid,))
    return {"token": security.create_token(uid), "user": user_public(user)}


@router.post("/auth/login")
def login(body: LoginIn):
    email = body.email.strip().lower()
    fails = [t for t in _login_fails.get(email, []) if time.time() - t < 300]
    if len(fails) >= 8:
        raise AppError(429, "Too many failed sign-in attempts. Wait a few minutes and try again.", "rate_limited")
    user = db.one("SELECT * FROM users WHERE email=?", (email,))
    if not user or not security.verify_password(body.password, user["password_hash"]):
        fails.append(time.time())
        _login_fails[email] = fails
        raise AppError(401, "Incorrect email or password.", "bad_credentials")
    _login_fails.pop(email, None)
    return {"token": security.create_token(user["id"]), "user": user_public(user)}


@router.get("/auth/me")
def me(user=Depends(current_user)):
    return {"user": user_public(user)}


@router.put("/auth/profile")
def update_profile(body: ProfileIn, user=Depends(current_user)):
    if body.level is not None and body.level not in LEVELS:
        raise AppError(400, "Choose a valid learning level.")
    if body.robot_mode is not None and body.robot_mode not in ROBOT_MODES:
        raise AppError(400, "Choose a valid companion setting.")
    name = body.name.strip() if body.name else user["name"]
    db.run("UPDATE users SET name=?, level=?, robot_mode=? WHERE id=?",
           (name, body.level or user["level"], body.robot_mode or user["robot_mode"], user["id"]))
    return {"user": user_public(db.one("SELECT * FROM users WHERE id=?", (user["id"],)))}


@router.get("/profile/overview")
def profile_overview(tz_offset_minutes: int = Query(0), user=Depends(current_user)):
    return progress.overview(user["id"], tz_offset_minutes)


class HeartbeatIn(BaseModel):
    notebook_id: int
    section: str = "sources"
    tz_offset_minutes: int = 0


@router.post("/study/heartbeat")
def study_heartbeat(body: HeartbeatIn, user=Depends(current_user)):
    today = study.heartbeat(user["id"], body.notebook_id, body.section, body.tz_offset_minutes)
    return {"today_seconds": today, "new_achievements": progress.evaluate(user["id"], body.tz_offset_minutes)}


# ---------- notebooks ----------
class NotebookIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    color: int = 0


@router.get("/notebooks")
def notebooks(user=Depends(current_user)):
    return {"notebooks": repo.list_notebooks(user["id"])}


@router.post("/notebooks")
def create_notebook(body: NotebookIn, user=Depends(current_user)):
    nb = repo.create_notebook(user["id"], body.title, body.color)
    return {"notebook": nb, "new_achievements": progress.evaluate(user["id"])}


@router.get("/notebooks/{nid}")
def get_notebook(nid: int, user=Depends(current_user)):
    nb = repo.get_notebook(user["id"], nid)
    return {"notebook": dict(nb)}


@router.patch("/notebooks/{nid}")
def rename_notebook(nid: int, body: NotebookIn, user=Depends(current_user)):
    return {"notebook": repo.rename_notebook(user["id"], nid, body.title)}


@router.delete("/notebooks/{nid}")
def delete_notebook(nid: int, user=Depends(current_user)):
    repo.delete_notebook(user["id"], nid)
    return {"ok": True}


# ---------- sources ----------
@router.get("/notebooks/{nid}/sources")
def list_sources(nid: int, user=Depends(current_user)):
    repo.get_notebook(user["id"], nid)
    rows = db.all_("SELECT * FROM sources WHERE notebook_id=? AND user_id=? ORDER BY id", (nid, user["id"]))
    used = sum(r["size_bytes"] for r in rows)
    return {
        "sources": [repo.source_public(r) for r in rows],
        "used_bytes": used,
        "limit_bytes": int(settings.MAX_NOTEBOOK_MB * 1024 * 1024),
        "file_limit_bytes": int(settings.MAX_FILE_MB * 1024 * 1024),
    }


def _save_upload(f: UploadFile, max_bytes: int):
    """Stream to disk with a size cap. Returns (stored_name, size, sha256)."""
    ext = f.filename.rsplit(".", 1)[-1].lower()
    stored = f"{uuid.uuid4().hex}.{ext}"
    path = settings.uploads_dir / stored
    h, size = hashlib.sha256(), 0
    try:
        with open(path, "wb") as out:
            while True:
                chunk = f.file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise AppError(413, f"File is larger than the {settings.MAX_FILE_MB:g} MB per-file limit.", "too_large")
                h.update(chunk)
                out.write(chunk)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if size == 0:
        path.unlink(missing_ok=True)
        raise AppError(422, "This file is empty.", "empty_file")
    return stored, size, h.hexdigest()


@router.post("/notebooks/{nid}/sources")
def upload_sources(nid: int, background: BackgroundTasks, files: List[UploadFile] = File(...), user=Depends(current_user)):
    repo.get_notebook(user["id"], nid)
    limit = int(settings.MAX_NOTEBOOK_MB * 1024 * 1024)
    results = []
    for f in files:
        name = (f.filename or "").replace("\\", "/").split("/")[-1].strip()
        try:
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in extract.SUPPORTED:
                raise AppError(415, "Unsupported file type. Use PDF, DOCX or TXT.", "unsupported")
            f.filename = name
            used = db.one("SELECT COALESCE(SUM(size_bytes),0) AS n FROM sources WHERE notebook_id=?", (nid,))["n"]
            if used >= limit:
                raise AppError(413, f"This notebook has reached its {settings.MAX_NOTEBOOK_MB:g} MB source limit.", "notebook_full")
            stored, size, sha = _save_upload(f, int(settings.MAX_FILE_MB * 1024 * 1024))
            if used + size > limit:
                (settings.uploads_dir / stored).unlink(missing_ok=True)
                raise AppError(413, f"Adding this file would exceed the notebook's {settings.MAX_NOTEBOOK_MB:g} MB limit.", "notebook_full")
            if db.one("SELECT 1 FROM sources WHERE notebook_id=? AND sha256=?", (nid, sha)):
                (settings.uploads_dir / stored).unlink(missing_ok=True)
                raise AppError(409, "This exact file is already in the notebook.", "duplicate")
            sid = db.run(
                "INSERT INTO sources(notebook_id,user_id,filename,ext,stored_name,size_bytes,sha256,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,'processing',?)",
                (nid, user["id"], name, ext, stored, size, sha, db.now()),
            )
            background.add_task(pipeline.process_source, sid)
            repo.log_activity(user["id"], "source_uploaded", nid, {"source_id": sid})
            repo.touch_notebook(nid)
            results.append({"filename": name, "ok": True, "source": repo.source_public(db.one("SELECT * FROM sources WHERE id=?", (sid,)))})
        except AppError as e:
            results.append({"filename": name or "file", "ok": False, "error": e.message})
    return {"results": results}


@router.get("/sources/{sid}")
def source_detail(sid: int, user=Depends(current_user)):
    row = repo.get_source(user["id"], sid)
    first = db.all_("SELECT page, text FROM chunks WHERE source_id=? ORDER BY idx LIMIT 2", (sid,))
    d = repo.source_public(row)
    d["preview"] = "\n\n".join(r["text"] for r in first)[:1200]
    return {"source": d}


@router.get("/sources/{sid}/passages")
def source_passages(sid: int, page: int = 1, per_page: int = 20, user=Depends(current_user)):
    repo.get_source(user["id"], sid)  # 404 if not owned
    page = max(1, page)
    per_page = max(1, min(100, per_page))
    offset = (page - 1) * per_page
    rows = db.all_(
        "SELECT idx, page, text FROM chunks WHERE source_id=? ORDER BY idx LIMIT ? OFFSET ?",
        (sid, per_page, offset),
    )
    total = db.one("SELECT COUNT(*) AS n FROM chunks WHERE source_id=?", (sid,))["n"]
    return {
        "source_id": sid,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": max(1, (total + per_page - 1) // per_page),
        "passages": [{"idx": r["idx"], "page": r["page"], "text": r["text"]} for r in rows],
    }


@router.post("/sources/{sid}/retry")
def retry_source(sid: int, background: BackgroundTasks, user=Depends(current_user)):
    row = repo.get_source(user["id"], sid)
    if row["status"] == "processing":
        raise AppError(409, "This source is already being processed.")
    db.run("UPDATE sources SET status='processing', error=NULL WHERE id=?", (sid,))
    background.add_task(pipeline.process_source, sid)
    return {"source": repo.source_public(repo.get_source(user["id"], sid))}


@router.delete("/sources/{sid}")
def delete_source(sid: int, user=Depends(current_user)):
    repo.delete_source(user["id"], sid)
    return {"ok": True}


# ---------- chat (server-sent events) ----------
class ChatIn(BaseModel):
    message: str = Field(max_length=4000)
    source_ids: Optional[List[int]] = None
    replace_from: Optional[int] = None  # edit & resubmit: replaces this question and everything after it


def _sse(obj):
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


@router.get("/notebooks/{nid}/messages")
def messages(nid: int, user=Depends(current_user)):
    return {"messages": repo.list_messages(user["id"], nid)}


@router.post("/notebooks/{nid}/chat")
def chat(nid: int, body: ChatIn, user=Depends(current_user)):
    """Streams: evidence (instant, local) -> tokens (AI explanation) -> done | error.
    Each request is independent; a failure only produces an 'error' event for THIS request."""
    text = (body.message or "").strip()
    if not text:
        raise AppError(400, "Type a question first.", "empty_message")
    ids = repo.validate_source_ids(user["id"], nid, body.source_ids)
    replace_from = body.replace_from
    if replace_from is not None:
        m = repo.get_message(user["id"], replace_from)
        if m["notebook_id"] != nid or m["role"] != "user":
            raise not_found("Message")

    def gen():
        with _chat_lock:
            busy = nid in _chat_busy
            if not busy:
                _chat_busy.add(nid)
        if busy:
            yield _sse({"type": "error", "code": "busy", "message": "Your previous question is still being answered. Please wait a moment."})
            return
        try:
            history = repo.list_messages(user["id"], nid)
            if replace_from is not None:
                history = [m for m in history if m["id"] < replace_from]
            for ev in rag.stream_answer(user["level"], ids, text, history):
                if ev["type"] != "final":
                    yield _sse(ev)
                    continue
                result = ev["result"]
                with db.conn() as c:  # nothing is saved unless the whole answer succeeded
                    if replace_from is not None:
                        c.execute("DELETE FROM messages WHERE notebook_id=? AND id>=?", (nid, replace_from))
                    uid_ = c.execute("INSERT INTO messages(notebook_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)",
                                     (nid, user["id"], "user", text, db.now())).lastrowid
                    meta = {"evidence": result["evidence"], "follow_ups": result["follow_ups"], "enough_evidence": result["enough_evidence"]}
                    aid = c.execute("INSERT INTO messages(notebook_id,user_id,role,content,meta,created_at) VALUES(?,?,?,?,?,?)",
                                    (nid, user["id"], "assistant", result["content"], db.jdump(meta), db.now())).lastrowid
                repo.log_activity(user["id"], "question", nid, {"source_ids": ids})
                repo.touch_notebook(nid)
                msgs = [repo.message_public(db.one("SELECT * FROM messages WHERE id=?", (i,))) for i in (uid_, aid)]
                yield _sse({"type": "done", "user_message": msgs[0], "assistant_message": msgs[1],
                            "new_achievements": progress.evaluate(user["id"])})
        except AppError as e:
            log.warning("chat failed notebook=%s code=%s", nid, e.code)
            yield _sse({"type": "error", "code": e.code, "message": e.message})
        except Exception:
            log.exception("chat crashed notebook=%s", nid)
            yield _sse({"type": "error", "code": "server_error", "message": "Something went wrong while answering. Please retry."})
        finally:
            with _chat_lock:
                _chat_busy.discard(nid)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/messages/{mid}")
def delete_message(mid: int, user=Depends(current_user)):
    repo.delete_message(user["id"], mid)
    return {"ok": True}


# ---------- quiz ----------
class QuizIn(BaseModel):
    source_ids: List[int]


class SubmitIn(BaseModel):
    answers: Dict[str, int]


@router.get("/notebooks/{nid}/quiz")
def get_quiz(nid: int, user=Depends(current_user)):
    repo.get_notebook(user["id"], nid)
    return {"quiz": quiz.current_quiz(user["id"], nid)}


@router.post("/notebooks/{nid}/quiz")
def make_quiz(nid: int, body: QuizIn, user=Depends(current_user)):
    ids = repo.validate_source_ids(user["id"], nid, body.source_ids)
    q = quiz.create_quiz(user["id"], nid, ids)
    repo.log_activity(user["id"], "quiz_generated", nid, {"quiz_id": q["id"], "source_ids": ids})
    repo.touch_notebook(nid)
    return {"quiz": q}


@router.get("/notebooks/{nid}/quizzes")
def list_quizzes_endpoint(nid: int, user=Depends(current_user)):
    repo.get_notebook(user["id"], nid)
    return {"quizzes": quiz.list_quizzes(user["id"], nid)}


@router.post("/quizzes/{qid}/submit")
def submit_quiz(qid: int, body: SubmitIn, user=Depends(current_user)):
    prev = db.one("SELECT answers, submitted_at FROM quizzes WHERE id=? AND user_id=?", (qid, user["id"]))
    already = bool(prev and prev["submitted_at"] and db.jload(prev["answers"], {}) == {str(k): int(v) for k, v in body.answers.items()})
    nid, res = quiz.submit(user["id"], qid, body.answers)
    if not already:  # a double-click / identical resubmission must not count twice
        repo.log_activity(user["id"], "quiz_submitted", nid, {"score": res["score"], "total": res["total"]})
    return {"result": res, "new_achievements": progress.evaluate(user["id"])}


# ---------- revision ----------
@router.get("/notebooks/{nid}/notes")
def list_notes(nid: int, user=Depends(current_user)):
    repo.get_notebook(user["id"], nid)
    return {"notes": notes.list_for_notebook(user["id"], nid)}


@router.post("/sources/{sid}/note")
def make_note(sid: int, background: BackgroundTasks, user=Depends(current_user)):
    row = repo.get_source(user["id"], sid)
    existing = db.one("SELECT status FROM revision_notes WHERE source_id=?", (sid,))
    if existing and existing["status"] == "generating":
        raise AppError(409, "Notes for this document are already being generated.")
    notes.start(user["id"], row)
    background.add_task(notes.generate, sid)
    return {"ok": True}


@router.post("/sources/{sid}/note/reviewed")
def note_reviewed(sid: int, user=Depends(current_user)):
    row = repo.get_source(user["id"], sid)
    note = db.one("SELECT status FROM revision_notes WHERE source_id=?", (sid,))
    if not note or note["status"] != "ready":
        raise AppError(400, "Generate the note first.", "no_note")
    today = db.now()[:10]
    dup = db.one("SELECT 1 FROM activity WHERE user_id=? AND kind='note_reviewed' AND meta=? AND substr(created_at,1,10)=?",
                 (user["id"], db.jdump({"source_id": sid}), today))
    if not dup:  # one review per document per day
        repo.log_activity(user["id"], "note_reviewed", row["notebook_id"], {"source_id": sid})
    return {"ok": True, "new_achievements": progress.evaluate(user["id"])}


@router.get("/sources/{sid}/note/export")
def export_note(sid: int, user=Depends(current_user)):
    """Download a single revision note as markdown text."""
    row = repo.get_source(user["id"], sid)
    note_row = db.one("SELECT status, content, updated_at FROM revision_notes WHERE source_id=?", (sid,))
    if not note_row or note_row["status"] != "ready":
        raise AppError(400, "Generate the note first.", "no_note")
    note = db.jload(note_row["content"], {})
    lines = [f"# {note.get('title', row['filename'])}", f"From: {row['filename']}", f"Generated: {note_row['updated_at']}", ""]
    s = note.get("summary", "")
    if s: lines += ["## Summary", "", s, ""]
    defs = note.get("definitions", [])
    if defs: lines += ["## Definitions", ""] + [f"- **{d['term']}:** {d['meaning']}" for d in defs] + [""]
    concepts = note.get("key_concepts", [])
    if concepts: lines += ["## Key Concepts", ""] + [f"- {c}" for c in concepts] + [""]
    facts = note.get("important_facts", [])
    if facts: lines += ["## Important Facts", ""] + [f"- {f}" for f in facts] + [""]
    md = lines.join("\n")
    return {"content": md, "filename": f"notes-{sid}.md"}


# ---------- data export ----------
@router.get("/export")
def export_data(user=Depends(current_user)):
    """Download the user's complete data as JSON: notebooks, sources, messages, quizzes, revision notes, activity, sessions, achievements."""
    uid = user["id"]
    user_out = {k: user[k] for k in user.keys()}
    notebooks = repo.list_notebooks(uid)
    out = {"user": user_out, "exported_at": db.now(), "notebooks": []}
    for nb in notebooks:
        nid = nb["id"]
        nb_out = {k: nb[k] for k in ("id", "title", "color", "created_at", "updated_at")}
        nb_out["sources"] = []
        for s in repo.list_sources(uid, nid):
            sid = s["id"]
            src = {k: s[k] for k in ("id", "filename", "ext", "size_bytes", "status", "error", "page_count", "chunk_count", "char_count", "created_at", "processed_at", "needs_reindex")}
            chunks = db.all_("SELECT idx, page, text FROM chunks WHERE source_id=? ORDER BY idx", (sid,))
            src["chunks"] = [{"idx": r["idx"], "page": r["page"], "text": r["text"]} for r in chunks]
            nb_out["sources"].append(src)
        nb_out["messages"] = repo.list_messages(uid, nid)
        nb_out["quiz"] = quiz.current_quiz(uid, nid)
        nb_out["notes"] = notes.list_for_notebook(uid, nid)
        out["notebooks"].append(nb_out)
    out["achievements"] = progress.overview(uid)["achievements"]
    out["study_sessions"] = [dict(r) for r in db.all_("SELECT * FROM study_sessions WHERE user_id=? ORDER BY id", (uid,))]
    out["activity"] = [dict(r) for r in db.all_("SELECT * FROM activity WHERE user_id=? ORDER BY id", (uid,))]
    payload = json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8")
    return StreamingResponse(
        iter([payload]),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="studygen-export-{uid}.json"'},
    )
