"""HTTP-level tests. They need fastapi + httpx installed (pip install -r requirements-dev.txt).
They are skipped automatically when those packages are missing."""
import io
import json
import time
import unittest

from helpers import PHOTO, TempEnv, good_question

try:
    from fastapi.testclient import TestClient
    from app.main import app
    HAVE = True
except Exception:  # pragma: no cover
    HAVE = False

from app import llm, db  # noqa: E402


@unittest.skipUnless(HAVE, "fastapi/httpx not installed")
class TestAPI(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.c = TestClient(app)

    def reg(self, email="a@x.com"):
        r = self.c.post("/api/auth/register", json={"name": "Asha", "email": email, "password": "password123"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["token"]}

    def wait_ready(self, h, nid, n=1):
        for _ in range(60):
            src = self.c.get(f"/api/notebooks/{nid}/sources", headers=h).json()["sources"]
            if len(src) >= n and all(s["status"] != "processing" for s in src):
                return src
            time.sleep(0.2)
        self.fail("processing did not finish")

    def test_auth_flow_and_protection(self):
        self.assertEqual(self.c.get("/api/notebooks").status_code, 401)
        h = self.reg()
        self.assertEqual(self.c.get("/api/auth/me", headers=h).json()["user"]["email"], "a@x.com")
        self.assertEqual(self.c.post("/api/auth/register", json={"name": "A", "email": "a@x.com", "password": "password123"}).status_code, 409)
        self.assertEqual(self.c.post("/api/auth/login", json={"email": "a@x.com", "password": "bad"}).status_code, 401)
        self.assertEqual(self.c.post("/api/auth/login", json={"email": "A@x.com", "password": "password123"}).status_code, 200)
        ov = self.c.get("/api/profile/overview?tz_offset_minutes=330", headers=h).json()
        self.assertEqual(ov["stats"]["total_seconds"], 0)

    def test_full_notebook_flow(self):
        h = self.reg()
        nid = self.c.post("/api/notebooks", json={"title": "Bio"}, headers=h).json()["notebook"]["id"]
        files = [("files", ("bio.txt", io.BytesIO((PHOTO * 5).encode()), "text/plain")),
                 ("files", ("bad.exe", io.BytesIO(b"x"), "application/octet-stream"))]
        res = self.c.post(f"/api/notebooks/{nid}/sources", files=files, headers=h).json()["results"]
        self.assertTrue(res[0]["ok"])
        self.assertFalse(res[1]["ok"])
        dup = self.c.post(f"/api/notebooks/{nid}/sources", files=[("files", ("copy.txt", io.BytesIO((PHOTO * 5).encode()), "text/plain"))], headers=h).json()["results"]
        self.assertFalse(dup[0]["ok"])
        src = self.wait_ready(h, nid)
        self.assertEqual(src[0]["status"], "ready")
        sid = src[0]["id"]

        llm.stream = lambda *a, **k: iter(["Light becomes sugar [E1].\n###META ", '{"enough_evidence": true, "used": [1], "follow_ups": ["Why?"]}'])
        r = self.c.post(f"/api/notebooks/{nid}/chat", json={"message": "How do plants use light?", "source_ids": [sid]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        events = [json.loads(l[6:]) for l in r.text.split("\n\n") if l.startswith("data: ")]
        self.assertEqual(events[0]["type"], "evidence")
        self.assertEqual(events[-1]["type"], "done")
        msgs = [events[-1]["user_message"], events[-1]["assistant_message"]]
        self.assertEqual(msgs[1]["evidence"][0]["filename"], "bio.txt")
        self.assertEqual(len(self.c.get(f"/api/notebooks/{nid}/messages", headers=h).json()["messages"]), 2)
        # a failed request produces ONE error event and leaves the history untouched
        def broken(*a, **k):
            raise llm.LLMError(504, "slow", "timeout")
            yield
        llm.stream = broken
        r = self.c.post(f"/api/notebooks/{nid}/chat", json={"message": "How does chlorophyll work with light?", "source_ids": [sid]}, headers=h)
        ev = [json.loads(l[6:]) for l in r.text.split("\n\n") if l.startswith("data: ")]
        self.assertEqual(ev[-1]["type"], "error")
        self.assertEqual(len(self.c.get(f"/api/notebooks/{nid}/messages", headers=h).json()["messages"]), 2)
        llm.stream = lambda *a, **k: iter(["Chlorophyll absorbs light [E1]."])
        r = self.c.post(f"/api/notebooks/{nid}/chat", json={"message": "What does chlorophyll do with light?", "source_ids": [sid], "replace_from": msgs[0]["id"]}, headers=h)
        self.assertIn('"type": "done"', r.text)
        self.assertEqual(len(self.c.get(f"/api/notebooks/{nid}/messages", headers=h).json()["messages"]), 2)
        self.assertEqual(self.c.post(f"/api/notebooks/{nid}/chat", json={"message": "   "}, headers=h).status_code, 400)
        last_user = self.c.get(f"/api/notebooks/{nid}/messages", headers=h).json()["messages"][0]["id"]
        self.assertEqual(self.c.delete(f"/api/messages/{last_user}", headers=h).status_code, 200)
        self.assertEqual(self.c.get(f"/api/notebooks/{nid}/messages", headers=h).json()["messages"], [])

        n = {"i": 0}

        def quiz_llm(*a, **k):
            qs = []
            for _ in range(8):
                n["i"] += 1
                qs.append(good_question(n["i"], f"c{n['i']}"))
            return json.dumps({"questions": qs})
        llm.complete = quiz_llm
        q = self.c.post(f"/api/notebooks/{nid}/quiz", json={"source_ids": [sid]}, headers=h).json()["quiz"]
        self.assertEqual(len(q["questions"]), 15)
        bad = self.c.post(f"/api/quizzes/{q['id']}/submit", json={"answers": {"0": 1}}, headers=h)
        self.assertEqual(bad.status_code, 400)
        res = self.c.post(f"/api/quizzes/{q['id']}/submit", json={"answers": {str(i): 0 for i in range(15)}}, headers=h).json()["result"]
        self.assertEqual(res["total"], 15)

        def note_llm(*a, **k):
            return json.dumps({"title": "T", "summary": "S", "definitions": [], "key_concepts": ["k"], "important_facts": ["f"]})
        llm.complete = note_llm
        for _ in range(2):
            self.assertEqual(self.c.post(f"/api/sources/{sid}/note", headers=h).status_code, 200)
            for _ in range(30):
                st = self.c.get(f"/api/notebooks/{nid}/notes", headers=h).json()["notes"][0]["status"]
                if st != "generating":
                    break
                time.sleep(0.2)
        self.assertEqual(db.one("SELECT COUNT(*) n FROM revision_notes")["n"], 1)
        hb = self.c.post("/api/study/heartbeat", json={"notebook_id": nid, "section": "ask", "tz_offset_minutes": 0}, headers=h)
        self.assertEqual(hb.status_code, 200)

        self.assertEqual(self.c.delete(f"/api/sources/{sid}", headers=h).status_code, 200)
        self.assertEqual(self.c.delete(f"/api/notebooks/{nid}", headers=h).status_code, 200)

    def test_cross_user_access_is_404(self):
        h1, h2 = self.reg("a@x.com"), self.reg("b@x.com")
        nid = self.c.post("/api/notebooks", json={"title": "Mine"}, headers=h1).json()["notebook"]["id"]
        for method, url in [("get", f"/api/notebooks/{nid}"), ("get", f"/api/notebooks/{nid}/sources"),
                            ("get", f"/api/notebooks/{nid}/messages"), ("get", f"/api/notebooks/{nid}/quiz"),
                            ("get", f"/api/notebooks/{nid}/notes"), ("delete", f"/api/notebooks/{nid}")]:
            self.assertEqual(getattr(self.c, method)(url, headers=h2).status_code, 404, url)
        self.assertEqual(self.c.get("/api/notebooks", headers=h2).json()["notebooks"], [])

    def test_health_has_no_secrets(self):
        body = self.c.get("/api/health").text
        self.assertNotIn("test-key", body)
        self.assertIn("embedding_state", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
