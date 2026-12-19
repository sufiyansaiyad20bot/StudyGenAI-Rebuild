import json
import unittest
from pathlib import Path

from helpers import (NEWTON, PHOTO, TempEnv, add_source, good_question, make_txt, make_user)
from app import chunking, db, embeddings, extract, llm, notes, progress, quiz, rag, repo, retrieval, security, vectorstore
from app.config import settings
from app.errors import AppError


def make_pdf(path, pages):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    for text in pages:
        y = 800
        for line in text:
            c.drawString(50, y, line)
            y -= 18
        c.showPage()
    c.save()


class TestSecurity(TempEnv, unittest.TestCase):
    def test_password_and_token(self):
        h = security.hash_password("secret123")
        self.assertNotIn("secret123", h)
        self.assertTrue(security.verify_password("secret123", h))
        self.assertFalse(security.verify_password("wrong", h))
        tok = security.create_token(7)
        self.assertEqual(security.decode_token(tok), 7)
        with self.assertRaises(AppError) as cm:
            security.decode_token(tok + "x")
        self.assertEqual(cm.exception.status, 401)


class TestChunking(unittest.TestCase):
    def test_overlap_and_size(self):
        text = " ".join(f"Sentence number {i} is here." for i in range(200))
        chunks = chunking.chunk_text(text, size=300, overlap=80)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(len(c) <= 330 for c in chunks))
        # overlap: the end of one chunk appears at the start of the next
        tail = chunks[0].split(". ")[-1]
        self.assertIn(tail.strip(" ."), chunks[1])

    def test_pages_preserved(self):
        ch = chunking.chunk_pages([(1, PHOTO * 3), (2, NEWTON * 3)], size=300, overlap=50)
        self.assertEqual({c["page"] for c in ch}, {1, 2})
        self.assertTrue(all("Newton" not in c["text"] for c in ch if c["page"] == 1))

    def test_huge_unbroken_text(self):
        self.assertTrue(all(len(c) <= 1000 for c in chunking.chunk_text("a" * 5000, size=1000)))


class TestExtract(TempEnv, unittest.TestCase):
    def test_txt_docx_pdf(self):
        p = make_txt("a.txt", PHOTO * 2)
        pages, _ = extract.extract(p, "txt")
        self.assertIn("Photosynthesis", pages[0][1])
        import docx
        d = docx.Document()
        d.add_paragraph(NEWTON * 2)
        dp = Path(self.tmp) / "b.docx"
        d.save(dp)
        pages, _ = extract.extract(dp, "docx")
        self.assertIn("Newton", pages[0][1])
        pp = Path(self.tmp) / "c.pdf"
        make_pdf(pp, [["Page one text about cells and membranes in biology."], ["Page two text about enzymes and catalysts here."]])
        pages, n = extract.extract(pp, "pdf")
        self.assertEqual([p for p, _ in pages], [1, 2])
        self.assertEqual(n, 2)

    def test_bad_files(self):
        empty = make_txt("e.txt", "   ")
        with self.assertRaises(AppError):
            extract.extract(empty, "txt")
        corrupt = Path(self.tmp) / "x.pdf"
        corrupt.write_bytes(b"not a pdf at all")
        with self.assertRaises(AppError) as cm:
            extract.extract(corrupt, "pdf")
        self.assertIn("PDF", cm.exception.message)
        bad_docx = Path(self.tmp) / "y.docx"
        bad_docx.write_bytes(b"nope")
        with self.assertRaises(AppError):
            extract.extract(bad_docx, "docx")
        with self.assertRaises(AppError):
            extract.extract(empty, "exe")

    def test_scanned_pdf_message(self):
        pp = Path(self.tmp) / "scan.pdf"
        make_pdf(pp, [[], []])  # pages with no text layer
        with self.assertRaises(AppError) as cm:
            extract.extract(pp, "pdf")
        self.assertIn("OCR", cm.exception.message)


class TestPipelineAndRag(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.uid = make_user()
        self.nb = repo.create_notebook(self.uid, "Biology")["id"]

    def test_processing_and_failure_states(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 6))
        s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        self.assertEqual(s["status"], "ready")
        self.assertGreater(s["chunk_count"], 0)
        bad = Path(self.tmp) / "bad.pdf"
        bad.write_bytes(b"garbage")
        sid2 = add_source(self.uid, self.nb, bad)
        s2 = db.one("SELECT * FROM sources WHERE id=?", (sid2,))
        self.assertEqual(s2["status"], "failed")
        self.assertTrue(s2["error"])
        self.assertEqual(db.one("SELECT COUNT(*) n FROM chunks WHERE source_id=?", (sid2,))["n"], 0)

    def test_retrieval_picks_right_source_and_page(self):
        pp = Path(self.tmp) / "science.pdf"
        make_pdf(pp, [["Photosynthesis converts light energy into chemical energy in plants.", "Chlorophyll absorbs sunlight in chloroplasts."],
                      ["Newton's second law says force equals mass times acceleration.", "Momentum is mass times velocity."]])
        sid = add_source(self.uid, self.nb, pp)
        hits = retrieval.retrieve([sid], "What does Newton's second law say about force and acceleration?")
        self.assertEqual(hits[0]["page"], 2)
        self.assertIn("Newton", hits[0]["text"])
        self.assertIn(hits[0]["match"], ("keyword+meaning", "keyword", "meaning"))

    def test_keyword_only_when_local_model_unavailable(self):
        from helpers import DownEmbedder
        embeddings.embedder = DownEmbedder()
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 6))
        s = db.one("SELECT embed_model, status FROM sources WHERE id=?", (sid,))
        self.assertEqual((s["embed_model"], s["status"]), ("bm25-only", "ready"))
        hits = retrieval.retrieve([sid], "How does chlorophyll absorb sunlight?")
        self.assertTrue(hits and hits[0]["match"] == "keyword")
        from helpers import FakeEmbedder
        embeddings.embedder = FakeEmbedder()  # model becomes available later -> file is flagged for re-index
        self.assertTrue(repo.source_public(db.one("SELECT * FROM sources WHERE id=?", (sid,)))["needs_reindex"])
        from app import pipeline
        pipeline.process_source(sid)
        self.assertEqual(db.one("SELECT embed_model FROM sources WHERE id=?", (sid,))["embed_model"], "fake:bow256")

    def test_hybrid_beats_single_signal_and_isolates_sources(self):
        s1 = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 6))
        s2 = add_source(self.uid, self.nb, make_txt("phys.txt", NEWTON * 6))
        only_bio = retrieval.retrieve([s1], "Newton force acceleration")
        self.assertTrue(all(h["source_id"] == s1 for h in only_bio))  # unselected sources never leak in
        both = retrieval.retrieve([s1, s2], "Newton force acceleration")
        self.assertEqual(both[0]["source_id"], s2)

    def _stream(self, text_chunks):
        llm.stream = lambda messages, **k: iter(text_chunks)

    def _run(self, sids, q, history=()):
        return list(rag.stream_answer("beginner", sids, q, list(history)))

    def test_answer_evidence_is_verbatim_and_separate(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))
        self._stream(["Plants turn light", " into sugar [E1].\n###ME", 'TA {"enough_evidence": true, "used": [1], "follow_ups": ["What is the Calvin cycle?"]}'])
        ev = self._run([sid], "How do plants make energy from light?")
        self.assertEqual(ev[0]["type"], "evidence")  # local evidence is available before the AI answers
        toks = "".join(e["text"] for e in ev if e["type"] == "token")
        self.assertNotIn("###", toks)  # the META marker is never shown to the student
        out = ev[-1]["result"]
        self.assertEqual(out["content"], "Plants turn light into sugar [E1].")
        item = out["evidence"][0]
        stored = [r["text"] for r in db.all_("SELECT text FROM chunks WHERE source_id=?", (sid,))]
        self.assertTrue(any(item["text"].rstrip(" .") in t for t in stored))  # genuine chunk text
        self.assertEqual(item["filename"], "bio.txt")
        self.assertNotEqual(item["text"], out["content"])
        self.assertEqual(out["follow_ups"], ["What is the Calvin cycle?"])
        self.assertIs(out["enough_evidence"], True)

    def test_no_evidence_skips_llm(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))
        llm.stream = lambda *a, **k: self.fail("LLM must not be called without evidence")
        out = self._run([sid], "zebra quantum xylophone")[-1]["result"]
        self.assertFalse(out["enough_evidence"])
        self.assertEqual(out["evidence"], [])

    def test_insufficient_and_missing_meta(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))
        self._stream(["The document does not cover this.\n###META", '{"enough_evidence": false, "used": [], "follow_ups": []}'])
        out = self._run([sid], "Explain the light reactions of photosynthesis")[-1]["result"]
        self.assertIs(out["enough_evidence"], False)
        self.assertTrue(all(e["supports_answer"] is False for e in out["evidence"]))
        self._stream(["Plain answer without the meta block."])  # model forgot the marker
        out = self._run([sid], "Explain the light reactions of photosynthesis")[-1]["result"]
        self.assertEqual(out["content"], "Plain answer without the meta block.")
        self.assertIsNone(out["enough_evidence"])
        self.assertTrue(out["evidence"])

    def test_provider_failure_mid_stream_raises_cleanly(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))

        def broken(messages, **k):
            yield "partial "
            raise llm.LLMError(502, "interrupted", "network")
        llm.stream = broken
        with self.assertRaises(AppError) as cm:
            self._run([sid], "How do plants use chlorophyll and light?")
        self.assertEqual(cm.exception.code, "network")

    def test_delete_source_cleans_everything(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))
        stored = db.one("SELECT stored_name FROM sources WHERE id=?", (sid,))["stored_name"]
        notes.start(self.uid, db.one("SELECT * FROM sources WHERE id=?", (sid,)))
        retrieval.retrieve([sid], "light energy")  # warms the FAISS/BM25 caches
        from app import bm25
        self.assertIn(sid, bm25._cache)
        repo.delete_source(self.uid, sid)
        self.assertNotIn(sid, bm25._cache)
        self.assertEqual(db.one("SELECT COUNT(*) n FROM chunks WHERE source_id=?", (sid,))["n"], 0)
        self.assertEqual(db.one("SELECT COUNT(*) n FROM revision_notes WHERE source_id=?", (sid,))["n"], 0)
        self.assertFalse((settings.uploads_dir / stored).exists())
        self.assertFalse((settings.indexes_dir / f"source_{sid}.faiss").exists())
        self.assertFalse([k for k in vectorstore._cache if k[0] == sid])

    def test_delete_notebook_cascades(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 4))
        db.run("INSERT INTO messages(notebook_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)", (self.nb, self.uid, "user", "hi", db.now()))
        repo.delete_notebook(self.uid, self.nb)
        for t in ("sources", "chunks", "messages"):
            self.assertEqual(db.one(f"SELECT COUNT(*) n FROM {t}")["n"], 0, t)

    def test_retry_failed_source(self):
        bad = Path(self.tmp) / "late.txt"
        bad.write_text("x")
        sid = add_source(self.uid, self.nb, bad)
        self.assertEqual(db.one("SELECT status FROM sources WHERE id=?", (sid,))["status"], "failed")
        stored = db.one("SELECT stored_name FROM sources WHERE id=?", (sid,))["stored_name"]
        (settings.uploads_dir / stored).write_text(PHOTO * 5)
        from app import pipeline
        pipeline.process_source(sid)
        self.assertEqual(db.one("SELECT status FROM sources WHERE id=?", (sid,))["status"], "ready")


class TestIsolation(TempEnv, unittest.TestCase):
    def test_users_cannot_touch_each_others_data(self):
        a, b = make_user("a@x.com"), make_user("b@x.com")
        nb = repo.create_notebook(a, "Private")["id"]
        sid = add_source(a, nb, make_txt("p.txt", PHOTO * 4))
        db.run("INSERT INTO messages(notebook_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)", (nb, a, "user", "q", db.now()))
        mid = db.one("SELECT id FROM messages")["id"]
        calls = [lambda: repo.get_notebook(b, nb), lambda: repo.get_source(b, sid),
                 lambda: repo.delete_source(b, sid), lambda: repo.delete_notebook(b, nb),
                 lambda: repo.rename_notebook(b, nb, "x"), lambda: repo.list_messages(b, nb),
                 lambda: repo.delete_message(b, mid), lambda: repo.validate_source_ids(b, nb, [sid]),
                 lambda: quiz.submit(b, 1, {}), lambda: notes.list_for_notebook(b, nb) or (_ for _ in ()).throw(AppError(404, "empty"))]
        for fn in calls:
            with self.assertRaises(AppError) as cm:
                fn()
            self.assertEqual(cm.exception.status, 404)
        self.assertEqual(repo.list_notebooks(b), [])
        self.assertEqual(len(repo.list_notebooks(a)), 1)


class TestQuiz(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.uid = make_user()
        self.nb = repo.create_notebook(self.uid, "Science")["id"]
        self.sid = add_source(self.uid, self.nb, make_txt("s.txt", (PHOTO + NEWTON) * 30))

    def test_validate_question(self):
        self.assertIsNotNone(quiz.validate_question(good_question(1)))
        bad = [dict(good_question(1), options=["a", "b", "c"]),
               dict(good_question(1), options=["a", "a", "b", "c"]),
               dict(good_question(1), answer_index=7),
               dict(good_question(1), explanation=""),
               dict(good_question(1), question="short"), "junk", None]
        for b in bad:
            self.assertIsNone(quiz.validate_question(b), b)
        self.assertEqual(quiz.validate_question(dict(good_question(1), answer_index="B"))["answer"], 1)

    def test_exactly_15_with_repair(self):
        counter = {"n": 0, "calls": 0}

        def fake(messages, json_mode=False, **kw):
            counter["calls"] += 1
            qs = []
            for _ in range(4):  # only 4 good per call + invalid ones + a duplicate
                counter["n"] += 1
                qs.append(good_question(counter["n"], f"topic{counter['n']}"))
            qs.append({"question": "broken", "options": ["x"]})
            qs.append(dict(qs[0]))
            return json.dumps({"questions": qs})
        llm.complete = fake
        q = quiz.create_quiz(self.uid, self.nb, [self.sid])
        self.assertEqual(len(q["questions"]), 15)
        self.assertGreater(counter["calls"], 3)  # repair rounds ran
        self.assertTrue(all(len(x["options"]) == 4 for x in q["questions"]))
        self.assertNotIn("answer", q["questions"][0])  # answers not leaked before submit
        stored = db.jload(db.one("SELECT questions FROM quizzes")["questions"])
        self.assertEqual(len({x["q"] for x in stored}), 15)
        for x in stored:
            self.assertTrue(x["options"][x["answer"]].startswith("Correct answer"))

    def test_malformed_json_then_good(self):
        state = {"n": 0}

        def fake(messages, json_mode=False, **kw):
            state["n"] += 1
            if state["n"] <= 2:
                return "not json at all"
            return json.dumps({"questions": [good_question(state["n"] * 10 + i, f"t{state['n']}x{i}") for i in range(8)]})
        llm.complete = fake
        self.assertEqual(len(quiz.create_quiz(self.uid, self.nb, [self.sid])["questions"]), 15)

    def test_never_saves_fewer_than_15(self):
        llm.complete = lambda *a, **k: json.dumps({"questions": [good_question(1)]})
        with self.assertRaises(AppError) as cm:
            quiz.create_quiz(self.uid, self.nb, [self.sid])
        self.assertEqual(cm.exception.code, "quiz_incomplete")
        self.assertEqual(db.one("SELECT COUNT(*) n FROM quizzes")["n"], 0)

    def test_rate_limit_is_reported(self):
        def boom(*a, **k):
            raise llm.LLMError(429, "rate", "rate_limited")
        llm.complete = boom
        with self.assertRaises(AppError) as cm:
            quiz.create_quiz(self.uid, self.nb, [self.sid])
        self.assertEqual(cm.exception.code, "rate_limited")

    def test_submit_score_and_single_quiz(self):
        n = {"i": 0}

        def fake(*a, **k):
            return json.dumps({"questions": [good_question(n.__setitem__("i", n["i"] + 1) or n["i"], f"c{n['i']}") for _ in range(8)]})
        llm.complete = fake
        q = quiz.create_quiz(self.uid, self.nb, [self.sid])
        stored = db.jload(db.one("SELECT questions FROM quizzes WHERE id=?", (q["id"],))["questions"])
        answers = {str(i): stored[i]["answer"] for i in range(15)}
        answers["0"] = (stored[0]["answer"] + 1) % 4
        with self.assertRaises(AppError):
            quiz.submit(self.uid, q["id"], {"0": 1})  # incomplete
        _, res = quiz.submit(self.uid, q["id"], answers)
        self.assertEqual((res["score"], res["total"]), (14, 15))
        self.assertTrue(res["review"][0]["explanation"])
        q2 = quiz.create_quiz(self.uid, self.nb, [self.sid])  # new quiz added to history
        self.assertEqual(db.one("SELECT COUNT(*) n FROM quizzes")["n"], 2)
        self.assertNotEqual(q["id"], q2["id"])
        current = quiz.current_quiz(self.uid, self.nb)
        self.assertEqual(current["id"], q2["id"])
        self.assertFalse(current["submitted"])


class TestNotes(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.uid = make_user()
        self.nb = repo.create_notebook(self.uid, "N")["id"]

    def fake_note(self, messages, json_mode=False, **kw):
        sysmsg = messages[0]["content"]
        if "Summarise this part" in sysmsg:
            return json.dumps({"summary": "part", "terms": [{"term": "T", "meaning": "M"}], "facts": ["f"]})
        return json.dumps({"title": "Photosynthesis", "summary": "Plants make glucose.",
                           "definitions": [{"term": "ATP", "meaning": "energy carrier"}, {"term": "", "meaning": "bad"}],
                           "key_concepts": ["Light reactions"], "important_facts": ["Chlorophyll absorbs light"]})

    def test_one_note_per_document_no_duplicates(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 8))
        llm.complete = self.fake_note
        src = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        for _ in range(3):
            notes.start(self.uid, src)
            notes.generate(sid)
        self.assertEqual(db.one("SELECT COUNT(*) n FROM revision_notes")["n"], 1)
        item = notes.list_for_notebook(self.uid, self.nb)[0]
        self.assertEqual(item["status"], "ready")
        self.assertEqual(len(item["note"]["definitions"]), 1)  # invalid definition dropped

    def test_failed_regeneration_keeps_old_note(self):
        sid = add_source(self.uid, self.nb, make_txt("bio.txt", PHOTO * 8))
        src = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        llm.complete = self.fake_note
        notes.start(self.uid, src)
        notes.generate(sid)

        def boom(*a, **k):
            raise llm.LLMError(429, "slow down", "rate_limited")
        llm.complete = boom
        notes.start(self.uid, src)
        notes.generate(sid)
        item = notes.list_for_notebook(self.uid, self.nb)[0]
        self.assertEqual(item["status"], "failed")
        self.assertIsNotNone(item["note"])

    def test_too_short_and_large_book(self):
        sid = add_source(self.uid, self.nb, make_txt("tiny.txt", "A short note about cells that is long enough to be indexed."))
        llm.complete = self.fake_note
        notes.start(self.uid, db.one("SELECT * FROM sources WHERE id=?", (sid,)))
        notes.generate(sid)
        self.assertEqual(notes.list_for_notebook(self.uid, self.nb)[0]["status"], "failed")
        calls = {"n": 0}

        def counting(messages, **kw):
            calls["n"] += 1
            return self.fake_note(messages, **kw)
        llm.complete = counting
        big = notes.build_note("book.pdf", [PHOTO * 5] * 400)  # ~800k chars
        self.assertEqual(big["title"], "Photosynthesis")
        self.assertLessEqual(calls["n"], notes.MAX_SEGMENTS + 1)  # bounded provider calls


class TestLLMClient(TempEnv, unittest.TestCase):
    def test_parse_json_variants(self):
        self.assertEqual(llm.parse_json('```json\n{"a":1}\n```'), {"a": 1})
        self.assertEqual(llm.parse_json('Sure! {"a": 2} hope that helps'), {"a": 2})
        with self.assertRaises(AppError):
            llm.parse_json("nope")

    def test_not_configured(self):
        settings.LLM_API_KEY = ""
        with self.assertRaises(AppError) as cm:
            llm.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(cm.exception.code, "not_configured")

    def test_retry_then_success_and_error_mapping(self):
        import requests as rq
        settings.LLM_API_KEY = "k"
        settings.LLM_MAX_RETRIES = 2
        seq = [429, 500, 200]
        sleeps = []

        class R:
            def __init__(s, code):
                s.status_code, s.headers = code, {}

            def json(s):
                return {"choices": [{"message": {"content": "ok"}}]} if s.status_code == 200 else {"error": {"message": "x"}}
        orig_post, orig_sleep = rq.post, llm.time.sleep
        rq.post = lambda *a, **k: R(seq.pop(0))
        llm.time.sleep = lambda s: sleeps.append(s)
        try:
            self.assertEqual(llm.complete([{"role": "user", "content": "hi"}]), "ok")
            self.assertEqual(len(sleeps), 2)
            rq.post = lambda *a, **k: R(429)
            with self.assertRaises(AppError) as cm:
                llm.complete([{"role": "user", "content": "hi"}])
            self.assertEqual(cm.exception.code, "rate_limited")
            rq.post = lambda *a, **k: R(401)
            with self.assertRaises(AppError) as cm:
                llm.complete([{"role": "user", "content": "hi"}])
            self.assertEqual(cm.exception.code, "invalid_key")

            def timeout(*a, **k):
                raise rq.Timeout()
            rq.post = timeout
            with self.assertRaises(AppError) as cm:
                llm.complete([{"role": "user", "content": "hi"}])
            self.assertEqual(cm.exception.code, "timeout")

            class S:  # streaming response
                status_code, headers = 200, {}
                def iter_lines(s, decode_unicode=True):
                    yield 'data: {"choices":[{"delta":{"content":"Hel"}}]}'
                    yield ": keep-alive"
                    yield 'data: {"choices":[{"delta":{"content":"lo"}}]}'
                    yield "data: [DONE]"
                def close(s): pass
            rq.post = lambda *a, **k: S()
            self.assertEqual("".join(llm.stream([{"role": "user", "content": "hi"}])), "Hello")
        finally:
            rq.post, llm.time.sleep = orig_post, orig_sleep


if __name__ == "__main__":
    unittest.main(verbosity=2)
