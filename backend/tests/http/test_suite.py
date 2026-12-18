r"""
Comprehensive black-box test suite for Study Gen AI (HTTP API against the live backend).
Run:  venv\Scripts\python.exe C:\Users\Lenovo\AppData\Local\Temp\kilo\test_suite.py
Exit code 0 = all passed, 1 = failures. Prints a per-section report.
"""
import io, json, sys, time, uuid, re
import requests

BASE = "http://127.0.0.1:8000/api"
RUN = uuid.uuid4().hex[:8]
RESULTS = []  # (section, name, ok, detail)

def check(section, name, cond, detail=""):
    RESULTS.append((section, name, bool(cond), detail))
    flag = "OK  " if cond else "FAIL"
    print(f"  [{flag}] {name}" + (f"  -- {detail}" if (detail and not cond) else ""))

def section(title):
    print(f"\n=== {title} ===")

def req(method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.request(method, BASE + path, headers=headers, timeout=kw.pop("timeout", 60), **kw)

def multipart(path, token, files, extra_fields=None):
    """files: list of (filename, bytes, content_type). Returns the POST response."""
    fs = [(f"files", (fn, data, ct)) for (fn, data, ct) in files]
    return requests.post(BASE + path, headers={"Authorization": f"Bearer {token}"},
                         files=fs, data=extra_fields or {}, timeout=120)

def register(name, email, pw="Password123", level="beginner"):
    r = req("POST", "/auth/register", json={"name": name, "email": email, "password": pw, "level": level})
    return r

def login(email, pw="Password123"):
    return req("POST", "/auth/login", json={"email": email, "password": pw})

def upload_txt(token, nid, filename, text):
    return multipart(f"/notebooks/{nid}/sources", token,
                     [(filename, text.encode("utf-8"), "text/plain")])

def wait_ready(token, sid, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = req("GET", f"/sources/{sid}", token)
        if r.ok:
            s = r.json()["source"]
            if s["status"] == "ready":
                return s
            if s["status"] == "failed":
                return s
        time.sleep(0.5)
    return None

def chat_events(token, nid, message, source_ids=None, replace_from=None, timeout=120):
    """Returns (events, final_or_none). events: list of parsed SSE dicts."""
    body = {"message": message}
    if source_ids is not None:
        body["source_ids"] = source_ids
    if replace_from is not None:
        body["replace_from"] = replace_from
    events = []
    final = None
    with requests.post(BASE + f"/notebooks/{nid}/chat",
                       headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                       json=body, stream=True, timeout=timeout) as r:
        if r.status_code != 200:
            return [{"type": "http_error", "status": r.status_code}], None
        buf = ""
        for raw in r.iter_lines(chunk_size=1024):
            if not raw:
                continue
            line = raw.decode("utf-8", "replace")
            if line.startswith("data:"):
                try:
                    ev = json.loads(line[5:].strip())
                except ValueError:
                    continue
                events.append(ev)
                if ev.get("type") == "done":
                    final = ev
                if ev.get("type") == "error":
                    final = ev
    return events, final

def done_content(final):
    if not final or final.get("type") != "done":
        return None
    return (final.get("assistant_message") or {}).get("content", "")

# =====================================================================
section("0. Health")
h = req("GET", "/health")
check("health", "status ok", h.ok and h.json().get("status") == "ok")
check("health", "LLM configured", h.json().get("llm_configured") is True)
check("health", "embedding ready (semantic)", h.json().get("embedding_state") == "ready", str(h.json().get("embedding_state")))
check("health", "vector backend faiss", h.json().get("vector_backend") == "faiss")
check("health", "hybrid retrieval", "hybrid" in h.json().get("retrieval", ""))

# =====================================================================
section("1. Auth - register/login/validation")
rA = register("Test Alpha", f"alpha_{RUN}@test.com")
check("auth", "register returns token+user", rA.ok and "token" in rA.json() and rA.json()["user"]["email"] == f"alpha_{RUN}@test.com")
AT = rA.json()["token"] if rA.ok else None

rB = register("Test Beta", f"beta_{RUN}@test.com")
BT = rB.json()["token"] if rB.ok else None
check("auth", "second user registers", rB.ok and BT)

# duplicate email
r = register("Dup", f"alpha_{RUN}@test.com")
check("auth", "duplicate email -> 409", r.status_code == 409, f"got {r.status_code}")

# invalid email
r = register("Bad", "not-an-email", pw="Password123")
check("auth", "invalid email rejected", r.status_code in (400, 422), f"got {r.status_code}")

# short password (pydantic min 8)
r = register("ShortPW", f"short_{RUN}@test.com", pw="short")
check("auth", "password < 8 rejected", r.status_code == 422, f"got {r.status_code}")

# invalid level
r = register("BadLevel", f"lvl_{RUN}@test.com", level="expert")
check("auth", "invalid level rejected", r.status_code == 400, f"got {r.status_code}")

# login
r = login(f"alpha_{RUN}@test.com")
check("auth", "login correct credentials", r.ok and "token" in r.json())
r = login(f"alpha_{RUN}@test.com", "WrongPassword999")
check("auth", "login wrong password -> 401", r.status_code == 401, f"got {r.status_code}")
r = login(f"nobody_{RUN}@test.com")
check("auth", "login nonexistent -> 401", r.status_code == 401, f"got {r.status_code}")

# /auth/me
r = req("GET", "/auth/me", AT)
check("auth", "/auth/me valid token", r.ok and r.json()["user"]["email"] == f"alpha_{RUN}@test.com")
r = req("GET", "/auth/me")
check("auth", "/auth/me no token -> 401", r.status_code == 401, f"got {r.status_code}")
r = req("GET", "/auth/me", headers={"Authorization": "Bearer garbage.token.here"})
check("auth", "/auth/me malformed token -> 401", r.status_code == 401, f"got {r.status_code}")
r = req("GET", "/auth/me", headers={"Authorization": "Bearer " + AT + "tampered"})
check("auth", "/auth/me tampered token -> 401", r.status_code == 401, f"got {r.status_code}")

# profile update
r = req("PUT", "/auth/profile", AT, json={"name": "Alpha Renamed", "level": "advanced", "robot_mode": "quiet"})
check("profile", "update profile valid", r.ok and r.json()["user"]["name"] == "Alpha Renamed" and r.json()["user"]["level"] == "advanced" and r.json()["user"]["robot_mode"] == "quiet")
r = req("PUT", "/auth/profile", AT, json={"level": "expert"})
check("profile", "update profile invalid level -> 400", r.status_code == 400, f"got {r.status_code}")
r = req("PUT", "/auth/profile", AT, json={"robot_mode": "loud"})
check("profile", "update profile invalid robot_mode -> 400", r.status_code == 400, f"got {r.status_code}")
# revert level to beginner for chat personalization (not required, but tidy)
req("PUT", "/auth/profile", AT, json={"level": "beginner"})

# login rate limiting (dedicated email, never succeeds)
rl_email = f"rl_{RUN}@test.com"
register("RateLimit", rl_email)
codes = []
for _ in range(10):
    rr = login(rl_email, "definitely-wrong")
    codes.append(rr.status_code)
check("auth", "login rate-limits after many failures (429)", 429 in codes, f"codes={codes}")

# =====================================================================
section("2. Notebooks - CRUD + cross-tenant")
r = req("POST", "/notebooks", AT, json={"title": f"Alpha Notebook {RUN}", "color": 1})
check("notebook", "create notebook", r.ok and r.json()["notebook"]["title"] == f"Alpha Notebook {RUN}")
NB = r.json()["notebook"]["id"] if r.ok else None
check("notebook", "create logs activity/new achievements", r.ok and "new_achievements" in r.json())

r = req("GET", "/notebooks", AT)
check("notebook", "list notebooks includes new", any(n["id"] == NB for n in r.json()["notebooks"]))

r = req("PATCH", f"/notebooks/{NB}", AT, json={"title": "Alpha Renamed NB", "color": 2})
check("notebook", "rename notebook", r.ok and r.json()["notebook"]["title"] == "Alpha Renamed NB")

r = req("GET", f"/notebooks/{NB}", AT)
check("notebook", "get notebook", r.ok and r.json()["notebook"]["id"] == NB)

# cross-tenant
if BT:
    r = req("GET", f"/notebooks/{NB}", BT)
    check("isolation", "beta cannot get alpha notebook -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("PATCH", f"/notebooks/{NB}", BT, json={"title": "hacked"})
    check("isolation", "beta cannot rename alpha notebook -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("DELETE", f"/notebooks/{NB}", BT)
    check("isolation", "beta cannot delete alpha notebook -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("GET", "/notebooks", BT)
    check("isolation", "beta list does not contain alpha notebook", NB not in [n["id"] for n in r.json()["notebooks"]])

# =====================================================================
section("3. Upload - valid / invalid / duplicate / traversal / size")
# valid TXT
CLOUD = ("Cloud computing is the on-demand availability of computing resources such as storage and processing power, "
         "without direct active management by the user. Virtualization allows multiple virtual machines to run on a single "
         "physical host. The main types are IaaS, PaaS, and SaaS. IaaS provides virtualized computing resources over the internet. "
         "PaaS offers a platform for developers to build applications. SaaS delivers software applications over the internet. "
         "Containers package an application with its dependencies for consistent deployment across environments.")
r = upload_txt(AT, NB, "cloud.txt", CLOUD)
check("upload", "upload txt ok", r.ok and r.json()["results"][0]["ok"], str(r.json())[:200])
SID = r.json()["results"][0]["source"]["id"] if r.ok and r.json()["results"][0].get("source") else None
src = wait_ready(AT, SID) if SID else None
check("upload", "txt processed ready", src is not None and src["status"] == "ready", str(src and src["status"]))
check("upload", "txt has chunks", src is not None and src["chunk_count"] > 0)
# public source shape doesn't expose embed_model; prove semantic search works for THIS source via a scoped chat
if src:
    _e, _f = chat_events(AT, NB, "What is cloud computing?", source_ids=[SID])
    check("upload", "txt semantically searchable (scoped chat returns evidence)",
          _f is not None and _f.get("type") == "done" and len((_f.get("assistant_message") or {}).get("evidence", [])) > 0)
check("upload", "needs_reindex false (model matches)", src is not None and src.get("needs_reindex") is False)

# second file in same notebook (DOCX-less: use another txt)
r = upload_txt(AT, NB, "notes.txt", "Photosynthesis converts light energy into chemical energy in plants. "
              "Chlorophyll absorbs light. The Calvin cycle fixes carbon dioxide into glucose. "
              "Respiration releases energy from glucose in cells. Mitochondria are the powerhouse of the cell.")
check("upload", "upload second txt ok", r.ok and r.json()["results"][0]["ok"])
SID2 = r.json()["results"][0]["source"]["id"]
wait_ready(AT, SID2)

# unsupported extension
r = multipart(f"/notebooks/{NB}/sources", AT, [("evil.exe", b"MZ\x90\x00fake", "application/octet-stream")])
check("upload", "unsupported .exe rejected per-file", r.ok and r.json()["results"][0]["ok"] is False and "unsupported" in (r.json()["results"][0].get("error") or "").lower(), str(r.json())[:200])
# image extension
r = multipart(f"/notebooks/{NB}/sources", AT, [("pic.png", b"\x89PNG\r\n\x1a\nfake", "image/png")])
check("upload", "unsupported .png rejected", r.ok and r.json()["results"][0]["ok"] is False)

# empty file
r = multipart(f"/notebooks/{NB}/sources", AT, [("empty.txt", b"", "text/plain")])
check("upload", "empty file rejected", r.ok and r.json()["results"][0]["ok"] is False and "empty" in (r.json()["results"][0].get("error") or "").lower(), str(r.json())[:200])

# duplicate content
r = upload_txt(AT, NB, "cloud_copy.txt", CLOUD)
check("upload", "duplicate content rejected", r.ok and r.json()["results"][0]["ok"] is False and "already" in (r.json()["results"][0].get("error") or "").lower(), str(r.json())[:200])

# path traversal filename
r = multipart(f"/notebooks/{NB}/sources", AT, [("../../evil.txt", b"Traversal test content that is long enough to pass the minimum threshold for extraction yes indeed.", "text/plain")])
check("upload", "path traversal filename sanitized", r.ok and r.json()["results"][0]["ok"] and ".." not in (r.json()["results"][0]["source"]["filename"]), str(r.json())[:200])

# too large (>20MB) - generate ~21MB
big = b"a" * (21 * 1024 * 1024)
r = multipart(f"/notebooks/{NB}/sources", AT, [("big.txt", big, "text/plain")])
check("upload", "file >20MB rejected", r.ok and r.json()["results"][0]["ok"] is False and ("large" in (r.json()["results"][0].get("error") or "").lower() or "limit" in (r.json()["results"][0].get("error") or "").lower()), str(r.json())[:200])

# malformed PDF (text named .pdf)
r = multipart(f"/notebooks/{NB}/sources", AT, [("fake.pdf", b"this is not a pdf at all just text", "application/pdf")])
check("upload", "malformed pdf rejected on processing", r.ok and r.json()["results"][0]["ok"])  # accepted as file, processing fails async
if r.ok and r.json()["results"][0].get("source"):
    bad_pdf_src = wait_ready(AT, r.json()["results"][0]["source"]["id"], timeout=60)
    check("upload", "malformed pdf -> status failed with error", bad_pdf_src is not None and bad_pdf_src["status"] == "failed" and bad_pdf_src.get("error"), str(bad_pdf_src and bad_pdf_src.get("error")))

# invalid DOCX (text named .docx)
r = multipart(f"/notebooks/{NB}/sources", AT, [("fake.docx", b"not a zip docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")])
check("upload", "malformed docx accepted then fails", r.ok and r.json()["results"][0]["ok"])
if r.ok and r.json()["results"][0].get("source"):
    bad_docx = wait_ready(AT, r.json()["results"][0]["source"]["id"], timeout=60)
    check("upload", "malformed docx -> status failed", bad_docx is not None and bad_docx["status"] == "failed")

# too-short txt
r = upload_txt(AT, NB, "tiny.txt", "hi")
check("upload", "too-short txt accepted then fails", r.ok and r.json()["results"][0]["ok"])
if r.ok and r.json()["results"][0].get("source"):
    tiny = wait_ready(AT, r.json()["results"][0]["source"]["id"], timeout=60)
    check("upload", "too-short txt -> status failed", tiny is not None and tiny["status"] == "failed")

# cross-tenant source access
if BT and SID:
    r = req("GET", f"/sources/{SID}", BT)
    check("isolation", "beta cannot get alpha source -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("POST", f"/sources/{SID}/retry", BT)
    check("isolation", "beta cannot retry alpha source -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("POST", f"/sources/{SID}/note", BT)
    check("isolation", "beta cannot generate alpha source note -> 404", r.status_code == 404, f"got {r.status_code}")
    r = req("DELETE", f"/sources/{SID}", BT)
    check("isolation", "beta cannot delete alpha source -> 404", r.status_code == 404, f"got {r.status_code}")

# =====================================================================
section("4. Chat - happy path, no-evidence, validation, isolation, edit/delete")
if SID:
    # happy: no source_ids (uses all ready in notebook)
    evs, fin = chat_events(AT, NB, "What is cloud computing?")
    content = done_content(fin)
    check("chat", "chat returns done with content", fin is not None and fin.get("type") == "done" and content and len(content) > 40, f"final={fin and fin.get('type')} len={len(content or '')}")
    check("chat", "chat includes evidence", fin is not None and (fin.get("assistant_message") or {}).get("evidence"), "")
    check("chat", "chat evidence supports_answer flag present", fin is not None and all("supports_answer" in e for e in (fin.get("assistant_message") or {}).get("evidence", [])[:1]) if (fin.get("assistant_message") or {}).get("evidence") else False)
    check("chat", "chat has follow_ups", fin is not None and (fin.get("assistant_message") or {}).get("follow_ups") is not None)

    # happy with explicit source_ids
    evs2, fin2 = chat_events(AT, NB, "What is IaaS?", source_ids=[SID])
    check("chat", "chat with explicit source_ids works", fin2 is not None and fin2.get("type") == "done" and done_content(fin2))

    # no-evidence: unrelated question about cloud sources
    evs3, fin3 = chat_events(AT, NB, "Explain the principles of structural engineering in suspension bridges.")
    c3 = done_content(fin3)
    en3 = (fin3.get("assistant_message") or {}).get("enough_evidence") if fin3 else None
    ev3 = (fin3.get("assistant_message") or {}).get("evidence") if fin3 else None
    check("chat", "unrelated question returns gracefully (done, no crash)", fin3 is not None and fin3.get("type") == "done" and c3)
    check("chat", "unrelated question flagged insufficient evidence", en3 is False, f"enough={en3} nev={len(ev3) if ev3 else 'na'}")

    # empty message
    evs4, fin4 = chat_events(AT, NB, "   ")
    check("chat", "empty message rejected (http 400 or error event)", (fin4 and fin4.get("type") == "error") or (evs4 and evs4[0].get("type") == "http_error" and evs4[0].get("status") == 400), str(fin4 and fin4.get("type")))

    # chat with a source from another notebook (use beta's later) -- skip if no beta notebook
    # chat with non-ready source: use the malformed pdf source if it failed
    # (skip if unavailable)

    # messages persisted
    r = req("GET", f"/notebooks/{NB}/messages", AT)
    msgs = r.json()["messages"] if r.ok else []
    check("chat", "messages persisted (user+assistant)", len(msgs) >= 2 and any(m["role"] == "user" for m in msgs) and any(m["role"] == "assistant" for m in msgs))

    # edit & resubmit (replace_from)
    user_msgs = [m for m in msgs if m["role"] == "user"]
    if user_msgs:
        first_uid = user_msgs[0]["id"]
        evs5, fin5 = chat_events(AT, NB, "What is virtualization? (edited)", source_ids=[SID], replace_from=first_uid)
        check("chat", "edit/resubmit (replace_from) works", fin5 is not None and fin5.get("type") == "done" and done_content(fin5))
        r = req("GET", f"/notebooks/{NB}/messages", AT)
        msgs2 = r.json()["messages"] if r.ok else []
        # old first user message and anything after it should be gone; new last message should be the edited one
        check("chat", "edit/resubmit removed replaced messages", all(m["id"] != first_uid for m in msgs2))
        check("chat", "edit/resubmit kept a newer assistant message", any(m["role"] == "assistant" for m in msgs2[-2:]))

    # delete a message removes its assistant reply
    r = req("GET", f"/notebooks/{NB}/messages", AT)
    msgs3 = r.json()["messages"] if r.ok else []
    um = [m for m in msgs3 if m["role"] == "user"]
    if um:
        before = len(msgs3)
        r = req("DELETE", f"/messages/{um[-1]['id']}", AT)
        check("chat", "delete user message ok", r.ok)
        r = req("GET", f"/notebooks/{NB}/messages", AT)
        after = r.json()["messages"] if r.ok else []
        check("chat", "delete user message removed it and its answer", len(after) < before and not any(m["id"] == um[-1]["id"] for m in after))

# cross-tenant chat
if BT and NB:
    r = req("POST", f"/notebooks/{NB}/chat", BT, json={"message": "hi", "source_ids": [SID] if SID else []})
    # beta using alpha's notebook -> notebook ownership 404 (or source 404)
    check("isolation", "beta cannot chat in alpha notebook -> 404", r.status_code == 404, f"got {r.status_code}")

# chat with non-ready source (the malformed pdf source)
bad_sid = None
if r.ok and False:
    pass
# find a failed source in NB
r = req("GET", f"/notebooks/{NB}/sources", AT)
failed = [s for s in r.json()["sources"] if s["status"] == "failed"]
if failed:
    evs, fin = chat_events(AT, NB, "what?", source_ids=[failed[0]["id"]])
    check("chat", "chat with non-ready source -> 400 source_not_ready",
          (fin and fin.get("type") == "error" and fin.get("code") == "source_not_ready") or evs[0].get("type") == "http_error" and evs[0].get("status") == 400,
          str(fin and fin.get("code")))

# chat no sources at all (empty notebook)
r = req("POST", "/notebooks", AT, json={"title": f"Empty NB {RUN}", "color": 0})
EMPTY = r.json()["notebook"]["id"] if r.ok else None
if EMPTY:
    _rr = requests.post(BASE + f"/notebooks/{EMPTY}/chat", headers={"Authorization": f"Bearer {AT}"},
                        json={"message": "hello there"}, timeout=60)
    _body = _rr.json() if _rr.headers.get("content-type", "").startswith("application/json") else {}
    check("chat", "chat with no ready sources -> 400 no_sources",
          _rr.status_code == 400 and _body.get("code") == "no_sources", f"status={_rr.status_code} code={_body.get('code')}")

# chat without auth
r = req("POST", f"/notebooks/{NB}/chat", json={"message": "hi", "source_ids": [SID] if SID else []})
check("isolation", "chat without token -> 401", r.status_code == 401, f"got {r.status_code}")

# =====================================================================
section("5. Quiz - generation, structure, submission, idempotency, isolation")
if SID:
    r = req("GET", f"/notebooks/{NB}/quiz", AT)
    check("quiz", "GET quiz before generating -> null", r.ok and r.json()["quiz"] is None)

    r = req("POST", f"/notebooks/{NB}/quiz", AT, json={"source_ids": [SID]})
    check("quiz", "generate quiz ok", r.ok and "quiz" in r.json(), str(r.text)[:200])
    quiz = r.json().get("quiz") if r.ok else None
    check("quiz", "quiz has 15 questions", quiz is not None and len(quiz["questions"]) == 15, f"n={len(quiz['questions']) if quiz else 0}")
    if quiz and quiz["questions"]:
        qs = quiz["questions"]
        check("quiz", "each question has 4 options", all(len(q["options"]) == 4 for q in qs))
        # pre-submit public quiz intentionally hides the correct answer and explanation (students must not see them)
        check("quiz", "pre-submit hides correct answer", all("answer" not in q and "answer_index" not in q for q in qs))
        check("quiz", "pre-submit hides explanation until submitted", all("explanation" not in q for q in qs))
        check("quiz", "difficulty valid", all(q.get("difficulty") in ("easy", "medium", "hard") for q in qs))
        check("quiz", "questions are distinct", len({q["q"] for q in qs}) == len(qs))
        # answer_index or answer key? check what the public shape uses
        keys = set(k for q in qs for k in q.keys())
        check("quiz", "question shape has q/options/difficulty/i", all({"q", "options", "difficulty", "i"} <= set(q) for q in qs))

    qid = quiz["id"] if quiz else None
    # submit all correct (find correct answers from a submitted review isn't available pre-submit; submit all 0 to test schema)
    # To test scoring, submit with all option 0 and verify structure + percent consistency
    answers0 = {str(q["i"]): 0 for q in quiz["questions"]} if quiz else {}
    r = req("POST", f"/quizzes/{qid}/submit", AT, json={"answers": answers0})
    check("quiz", "submit ok", r.ok and "result" in r.json(), str(r.text)[:200])
    if r.ok:
        res = r.json()["result"]
        check("quiz", "result score/total consistent", res["score"] + sum(1 for x in res["review"] if not x["correct"]) == res["total"])
        check("quiz", "percent matches score", abs(res["percent"] - round(100 * res["score"] / res["total"], 1)) < 0.2)
        check("quiz", "review has all questions with explanation", len(res["review"]) == 15 and all(x.get("explanation") for x in res["review"]))
        check("quiz", "review marks correct/selected", all(("correct" in x and "selected" in x) for x in res["review"]))
        check("quiz", "submit returns new_achievements", "new_achievements" in r.json())

    # incomplete submit -> 400
    r = req("POST", f"/quizzes/{qid}/submit", AT, json={"answers": {"0": 1, "1": 2}})
    check("quiz", "incomplete submit -> 400", r.status_code == 400, f"got {r.status_code}")
    # invalid answer index (out of range) -> treated incomplete -> 400
    bad_ans = {str(q["i"]): 0 for q in quiz["questions"]}
    bad_ans["0"] = 99
    r = req("POST", f"/quizzes/{qid}/submit", AT, json={"answers": bad_ans})
    check("quiz", "submit with out-of-range answer -> 400 incomplete", r.status_code == 400, f"got {r.status_code}")

    # double submit identical -> same result, not duplicated score (idempotent)
    r1 = req("POST", f"/quizzes/{qid}/submit", AT, json={"answers": answers0})
    r2 = req("POST", f"/quizzes/{qid}/submit", AT, json={"answers": answers0})
    check("quiz", "double submit same answers -> same score (idempotent)", r1.ok and r2.ok and r1.json()["result"]["score"] == r2.json()["result"]["score"])

    # cross-tenant submit on alpha quiz
    if BT:
        r = req("POST", f"/quizzes/{qid}/submit", BT, json={"answers": answers0})
        check("isolation", "beta cannot submit alpha quiz -> 404", r.status_code == 404, f"got {r.status_code}")
        r = req("GET", f"/notebooks/{NB}/quiz", BT)
        check("isolation", "beta cannot get alpha quiz -> null/404", (r.status_code == 404) or (r.ok and r.json()["quiz"] is None))

    # generate quiz with no sources / non-ready
    r = req("POST", f"/notebooks/{NB}/quiz", AT, json={"source_ids": [failed[0]["id"]]}) if failed else None
    if r is not None:
        check("quiz", "quiz with non-ready source -> 400", r.status_code == 400, f"got {r.status_code}")

# =====================================================================
section("6. Revision notes - generate, review, idempotency, isolation")
if SID:
    r = req("POST", f"/sources/{SID}/note", AT)
    check("revision", "request note generation", r.ok and r.json().get("ok") is True, str(r.text)[:200])
    # poll for ready
    note = None
    t0 = time.time()
    while time.time() - t0 < 120:
        r = req("GET", f"/notebooks/{NB}/notes", AT)
        if r.ok:
            notes = r.json()["notes"]
            match = [n for n in notes if n["source_id"] == SID]
            if match and match[0]["status"] == "ready":
                note = match[0]
                break
            if match and match[0]["status"] == "failed":
                break
        time.sleep(1)
    check("revision", "note becomes ready", note is not None and note["status"] == "ready", str(note and note["status"]))
    if note and note.get("note"):
        n = note["note"]
        check("revision", "note has title/summary", bool(n.get("title")) and bool(n.get("summary")))
        check("revision", "note has lists (definitions/key_concepts/important_facts)", isinstance(n.get("definitions"), list) and isinstance(n.get("key_concepts"), list) and isinstance(n.get("important_facts"), list))
        check("revision", "note counts within caps", len(n.get("definitions", [])) <= 8 and len(n.get("key_concepts", [])) <= 10 and len(n.get("important_facts", [])) <= 10)
    # regenerate -> same single note (no duplicate), wait for it to be ready again
    req("POST", f"/sources/{SID}/note", AT)
    note2 = None; _t0 = time.time()
    while time.time() - _t0 < 90:
        r = req("GET", f"/notebooks/{NB}/notes", AT)
        if r.ok:
            _m = [n for n in r.json()["notes"] if n["source_id"] == SID]
            if _m and _m[0]["status"] == "ready":
                note2 = _m[0]; break
            if _m and _m[0]["status"] == "failed":
                break
        time.sleep(1)
    check("revision", "regenerate completes (ready)", note2 is not None and note2["status"] == "ready")
    r = req("GET", f"/notebooks/{NB}/notes", AT)
    notes = r.json()["notes"] if r.ok else []
    check("revision", "regenerate does not duplicate note", sum(1 for n in notes if n["source_id"] == SID) == 1)
    # review (note is ready now)
    r = req("POST", f"/sources/{SID}/note/reviewed", AT)
    check("revision", "mark reviewed ok", r.ok and r.json().get("ok") is True, str(r.text)[:120])
    r = req("POST", f"/sources/{SID}/note/reviewed", AT)
    check("revision", "review twice same day ok (dedup)", r.ok and r.json().get("ok") is True, str(r.text)[:120])
    # review before generate on a fresh source (notes.txt) -> should be 400 no_note
    r = req("POST", f"/sources/{SID2}/note/reviewed", AT)
    check("revision", "review before generating -> 400", r.status_code == 400, f"got {r.status_code}")
    # cross-tenant note/review
    if BT:
        r = req("POST", f"/sources/{SID}/note/reviewed", BT)
        check("isolation", "beta cannot review alpha note -> 404", r.status_code == 404, f"got {r.status_code}")

# =====================================================================
section("7. Profile / progress / study / achievements")
if AT:
    r = req("GET", "/profile/overview", AT)
    check("profile", "overview returns stats+achievements", r.ok and "stats" in r.json() and "achievements" in r.json())
    if r.ok:
        st = r.json()["stats"]
        check("profile", "stats has xp/level", "xp" in st and "level" in st and "level" in st["level"])
        check("profile", "stats has streaks/streak fields", "current_streak" in st and "longest_streak" in st and "last_14_days" in st)
        check("profile", "achievements list has 12 entries", len(r.json()["achievements"]) == 12, f"n={len(r.json()['achievements'])}")
        check("profile", "first_notebook achievement unlocked (created notebook)", any(a["key"] == "first_notebook" and a["unlocked"] for a in r.json()["achievements"]))
        check("profile", "first_question achievement unlocked (asked questions)", any(a["key"] == "first_question" and a["unlocked"] for a in r.json()["achievements"]))
        check("profile", "first_quiz achievement unlocked (submitted quiz)", any(a["key"] == "first_quiz" and a["unlocked"] for a in r.json()["achievements"]))
        check("profile", "questions_asked > 0", st["questions_asked"] > 0)
        check("profile", "quizzes_taken > 0", st["quizzes_taken"] > 0)
        check("profile", "documents_studied > 0", st["documents_studied"] > 0)
    # heartbeat
    if NB:
        r = req("POST", "/study/heartbeat", AT, json={"notebook_id": NB, "section": "ask", "tz_offset_minutes": 0})
        check("study", "heartbeat returns today_seconds+achievements", r.ok and "today_seconds" in r.json() and "new_achievements" in r.json())
        r2 = req("POST", "/study/heartbeat", AT, json={"notebook_id": 999999, "section": "ask"})
        check("study", "heartbeat invalid notebook -> 404", r2.status_code == 404, f"got {r2.status_code}")

# =====================================================================
section("8. Protected endpoints require auth")
protected = [
    ("GET", "/notebooks"), ("GET", "/notebooks/1"), ("PATCH", "/notebooks/1"),
    ("DELETE", "/notebooks/1"), ("GET", "/notebooks/1/sources"), ("POST", "/notebooks/1/sources"),
    ("GET", "/notebooks/1/messages"), ("POST", "/notebooks/1/chat"),
    ("GET", "/notebooks/1/quiz"), ("POST", "/notebooks/1/quiz"),
    ("GET", "/notebooks/1/notes"), ("POST", "/quizzes/1/submit"),
    ("GET", "/profile/overview"), ("POST", "/study/heartbeat"),
]
for method, path in protected:
    r = req(method, path, json={} if method in ("POST", "PATCH") else None)
    check("authz", f"{method} {path} no token -> 401", r.status_code == 401, f"got {r.status_code}")

# =====================================================================
section("9. Cleanup")
if AT:
    if NB:
        req("DELETE", f"/notebooks/{NB}", AT)
    if EMPTY:
        req("DELETE", f"/notebooks/{EMPTY}", AT)
check("cleanup", "alpha notebook deleted", req("GET", f"/notebooks/{NB}", AT).status_code == 404 if NB else True)

# =====================================================================
total = len(RESULTS)
passed = sum(1 for _, _, ok, _ in RESULTS if ok)
failed = [(s, n, d) for s, n, ok, d in RESULTS if not ok]
print("\n" + "=" * 60)
print(f"RESULT: {passed}/{total} checks passed")
if failed:
    print(f"FAILURES ({len(failed)}):")
    for s, n, d in failed:
        print(f"  - [{s}] {n}" + (f"  -- {d}" if d else ""))
    sys.exit(1)
print("ALL CHECKS PASSED")
sys.exit(0)