"""Edge-case tests that a reviewer/examiner would run against the Study Gen AI backend.
Covers: security (SQLi/XSS/IDOR), data integrity (empty/corrupt/duplicate files),
boundary conditions (oversized files, long questions, empty queries), and auth edge cases.
"""
import io, json, os, sqlite3, sys, time, uuid, hashlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app import db
from app.repo import create_notebook, get_notebook
from app.security import create_token

client = TestClient(app)

def make_user(email=None):
    if email is None:
        email = f"reviewer-{uuid.uuid4().hex[:8]}@example.com"
    db.run("INSERT INTO users(email,name,password_hash,level,robot_mode,created_at) VALUES(?,?,?,?,?,?)",
           (email, "Reviewer", "x", "beginner", "full", db.now()))
    row = db.one("SELECT id FROM users WHERE email=?", (email,))
    return row["id"], email

def auth_header(uid):
    token = create_token(uid)
    return {"Authorization": f"Bearer {token}"}

def upload_file_api(uid, nid, filename, content_bytes, content_type="text/plain"):
    """Upload via the actual API endpoint."""
    r = client.post(f"/api/notebooks/{nid}/sources",
                    files={"files": (filename, io.BytesIO(content_bytes), content_type)},
                    headers=auth_header(uid))
    return r

results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not condition else ""))

# Ensure migration is applied
db.init_db()

# ============ AUTH / SECURITY ============
print("\n=== AUTH & SECURITY ===")

uid1, email1 = make_user()
uid2, email2 = make_user()
nb1 = create_notebook(uid1, "My Notebook")["id"]
nb2 = create_notebook(uid2, "Their Notebook")["id"]

# 1. Wrong password login
r = client.post("/api/auth/login", json={"email": email1, "password": "wrongpass"})
check("Wrong password returns 401", r.status_code == 401, f"got {r.status_code}")

# 2. Access another user's notebook (IDOR)
r = client.get(f"/api/notebooks/{nb2}", headers=auth_header(uid1))
check("Cannot access another user's notebook (GET)", r.status_code == 404, f"got {r.status_code}")

r = client.delete(f"/api/notebooks/{nb2}", headers=auth_header(uid1))
check("Cannot delete another user's notebook", r.status_code == 404, f"got {r.status_code}")

# 3. Malformed JWT token
r = client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-real-token"})
check("Malformed JWT returns 401", r.status_code == 401, f"got {r.status_code}")

# 4. Missing auth header
r = client.get("/api/auth/me")
check("Missing auth returns 401", r.status_code == 401, f"got {r.status_code}")

# 5. Register with existing email
r = client.post("/api/auth/register", json={"name": "Dup", "email": email1, "password": "Password123!", "level": "beginner"})
check("Duplicate email registration rejected", r.status_code == 409, f"got {r.status_code} body={r.text}")

# ============ DATA INTEGRITY ============
print("\n=== DATA INTEGRITY ===")

# 6. Empty file upload via API (returns 200 with per-file error, bulk upload pattern)
r = upload_file_api(uid1, nb1, "empty.txt", b"", "text/plain")
check("Empty file upload returns error in body (bulk pattern)", r.status_code == 200 and not r.json()["results"][0]["ok"], f"got {r.status_code} body={r.text}")

# 7. Binary file disguised as TXT
r = upload_file_api(uid1, nb1, "binary.txt", b"\x00\x01\x02\x03\x00\x04", "text/plain")
check("Binary file as TXT handled gracefully", r.status_code == 200, f"got {r.status_code} body={r.text[:200]}")

# 8. Very long filename
long_name = "A" * 200 + ".txt"
r = upload_file_api(uid1, nb1, long_name, b"Some real text content here for testing purposes.")
check("Very long filename handled", r.status_code == 200, f"got {r.status_code} body={r.text[:200]}")

# 9. Duplicate filename in same notebook (different content = allowed)
r1 = upload_file_api(uid1, nb1, "dup.txt", b"First version content.")
r2 = upload_file_api(uid1, nb1, "dup.txt", b"Second version content.")
check("Duplicate filename upload handled", r1.status_code == 200 and r2.status_code == 200, f"got {r1.status_code}, {r2.status_code}")

# 10. Exact duplicate file (same sha256) should be rejected
r3 = upload_file_api(uid1, nb1, "dup_copy.txt", b"First version content.")
check("Exact duplicate file rejected", r3.status_code == 200 and not r3.json()["results"][0]["ok"], f"got {r3.status_code} body={r3.text[:200]}")

# 11. Corrupted PDF
r = upload_file_api(uid1, nb1, "corrupt.pdf", b"%PDF-1.4\n%%EOF\nnot really a pdf", "application/pdf")
check("Corrupted PDF handled gracefully", r.status_code == 200, f"got {r.status_code} body={r.text[:200]}")

# ============ BOUNDARY CONDITIONS ============
print("\n=== BOUNDARY CONDITIONS ===")

# Create a ready source for chat/quiz tests
r_upload = upload_file_api(uid1, nb1, "boundary.txt", b"This is test content for boundary checking. " * 50)
upload_result = r_upload.json()["results"][0]
if upload_result["ok"]:
    sid = upload_result["source"]["id"]
else:
    # Create source directly in DB
    stored = f"{uuid.uuid4().hex}.txt"
    path = settings.uploads_dir / stored
    path.write_bytes(b"This is test content for boundary checking. " * 50)
    sha = hashlib.sha256(b"This is test content for boundary checking. " * 50).hexdigest()
    sid = db.run(
        "INSERT INTO sources(notebook_id,user_id,filename,ext,stored_name,size_bytes,sha256,status,error,page_count,chunk_count,char_count,embed_model,created_at,processed_at,needs_reindex) "
        "VALUES(?,?,?,?,?,?,?,'ready',NULL,0,1,100,NULL,?,?,0)",
        (nb1, uid1, "boundary.txt", "txt", stored, 100, sha, db.now(), db.now()))
    db.run("INSERT INTO chunks(source_id,notebook_id,idx,page,text,embedding,dim) VALUES(?,?,?,?,?,?,0)",
           (sid, nb1, 0, None, "This is test content for boundary checking. " * 50))

# 12. Question longer than 4000 chars
r = client.post(f"/api/notebooks/{nb1}/chat", json={"message": "A" * 5000, "source_ids": [sid]}, headers=auth_header(uid1))
check("Oversized question rejected", r.status_code == 422, f"got {r.status_code}")

# 13. Empty question
r = client.post(f"/api/notebooks/{nb1}/chat", json={"message": "", "source_ids": [sid]}, headers=auth_header(uid1))
check("Empty question rejected", r.status_code in (400, 422), f"got {r.status_code}")

# 14. Whitespace-only question
r = client.post(f"/api/notebooks/{nb1}/chat", json={"message": "   \n\t   ", "source_ids": [sid]}, headers=auth_header(uid1))
check("Whitespace-only question rejected", r.status_code in (400, 422), f"got {r.status_code}")

# 15. Chat with no sources selected
r = client.post(f"/api/notebooks/{nb1}/chat", json={"message": "What is this about?", "source_ids": []}, headers=auth_header(uid1))
check("Chat with no sources rejected", r.status_code in (400, 422), f"got {r.status_code}")

# 16. Nonexistent source IDs for quiz
r = client.post(f"/api/notebooks/{nb1}/quiz", json={"source_ids": [999999]}, headers=auth_header(uid1))
check("Nonexistent source IDs for quiz rejected", r.status_code in (400, 404), f"got {r.status_code}")

# ============ XSS / INJECTION ============
print("\n=== XSS & INJECTION ===")

# 17. XSS via notebook title
xss_title = "<script>alert('xss')</script>"
r = client.post("/api/notebooks", json={"title": xss_title, "color": 0}, headers=auth_header(uid1))
check("XSS notebook title stored (not executed server-side)", r.status_code in (200, 201), f"got {r.status_code}")
if r.status_code in (200, 201):
    r2 = client.get("/api/notebooks", headers=auth_header(uid1))
    check("XSS title comes back as raw string", xss_title in r2.text, f"title not in response")

# 18. SQL injection via source ID
r = client.get("/api/sources/1%20OR%201%3D1/passages", headers=auth_header(uid1))
check("SQL injection in source ID rejected", r.status_code in (404, 422), f"got {r.status_code}")

# 19. XSS via filename
xss_file = '"><img src=x onerror=alert(1)>.txt'
r = upload_file_api(uid1, nb1, xss_file, b"safe content", "text/plain")
check("XSS filename upload handled", r.status_code == 200, f"got {r.status_code} body={r.text[:200]}")

# ============ QUIZ / NOTES EDGE CASES ============
print("\n=== QUIZ & NOTES ===")

# 20. Quiz with no sources
r = client.post(f"/api/notebooks/{nb1}/quiz", json={"source_ids": []}, headers=auth_header(uid1))
check("Quiz generation with no sources rejected", r.status_code in (400, 422), f"got {r.status_code}")

# 21. Submit nonexistent quiz
r = client.post(f"/api/quizzes/{999999}/submit", json={"answers": {}}, headers=auth_header(uid1))
check("Submit nonexistent quiz returns 404", r.status_code == 404, f"got {r.status_code}")

# ============ EXPORT ============
print("\n=== EXPORT ===")

# 22. Export endpoint works
r = client.get("/api/export", headers=auth_header(uid1))
check("Export endpoint returns 200", r.status_code == 200, f"got {r.status_code}")
if r.status_code == 200:
    data = r.json()
    check("Export contains notebooks key", "notebooks" in data)
    check("Export contains user key", "user" in data)
    check("Export contains exported_at", "exported_at" in data)

# ============ SUMMARY ============
print(f"\n=== RESULTS: {sum(1 for _, ok, _ in results if ok)}/{len(results)} passed ===")
failed = [n for n, ok, _ in results if not ok]
if failed:
    print("FAILURES:", ", ".join(failed))
    sys.exit(1)
else:
    print("All edge-case tests passed.")
    sys.exit(0)
