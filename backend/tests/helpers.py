import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import zlib  # noqa: E402
from app import bm25, db, embeddings, llm, vectorstore  # noqa: E402
from app.config import settings  # noqa: E402


class FakeEmbedder:
    """Deterministic stand-in for the FastEmbed model (the real ONNX model needs a download)."""
    state, error = "ready", ""

    def available(self): return True
    def tag(self): return "fake:bow256"
    def wait_ready(self, timeout=0): return True
    def start_background_load(self): pass

    def _vec(self, t):
        import re
        v = np.zeros(256, dtype="float32")
        for w in re.findall(r"\w+", t.lower()):
            v[zlib.crc32(w.encode()) % 256] += 1
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_passages(self, texts): return np.vstack([self._vec(t) for t in texts])
    def embed_query(self, t): return self._vec(t)


class DownEmbedder(FakeEmbedder):
    """Model could not be loaded (e.g. first run offline)."""
    state, error = "unavailable", "offline"
    def available(self): return False
    def tag(self): return "bm25-only"


class TempEnv:
    """Fresh data dir + database per test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sg_test_")
        settings.DATA_DIR = Path(self.tmp)
        settings.LLM_API_KEY = "test-key"
        embeddings.embedder = FakeEmbedder()
        vectorstore._cache.clear()
        bm25.clear()
        db.init_db()
        self._orig_complete, self._orig_stream = llm.complete, llm.stream

    def tearDown(self):
        llm.complete, llm.stream = self._orig_complete, self._orig_stream
        vectorstore._cache.clear()
        bm25.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)


def make_user(email="a@example.com", name="Asha", level="beginner"):
    from app import security
    return db.run(
        "INSERT INTO users(email,name,password_hash,level,created_at) VALUES(?,?,?,?,?)",
        (email, name, security.hash_password("password123"), level, db.now()),
    )


def make_txt(name, text):
    p = Path(tempfile.mkdtemp(prefix="sg_f_")) / name
    p.write_text(text, encoding="utf-8")
    return p


def add_source(user_id, nid, path: Path):
    """Insert a source row for a file on disk and run the real processing pipeline."""
    import hashlib
    import uuid
    from app import pipeline
    ext = path.suffix.lstrip(".")
    stored = f"{uuid.uuid4().hex}.{ext}"
    shutil.copy(path, settings.uploads_dir / stored)
    data = path.read_bytes()
    sid = db.run(
        "INSERT INTO sources(notebook_id,user_id,filename,ext,stored_name,size_bytes,sha256,status,created_at) VALUES(?,?,?,?,?,?,?,'processing',?)",
        (nid, user_id, path.name, ext, stored, len(data), hashlib.sha256(data).hexdigest(), db.now()),
    )
    pipeline.process_source(sid)
    return sid


PHOTO = ("Photosynthesis is the process by which green plants convert light energy into chemical energy. "
         "Chlorophyll in the chloroplasts absorbs sunlight. The light reactions produce ATP and NADPH. "
         "The Calvin cycle uses ATP and NADPH to fix carbon dioxide into glucose. ")
NEWTON = ("Newton's second law states that force equals mass times acceleration. "
          "A larger force produces a larger acceleration for the same mass. "
          "Momentum is the product of mass and velocity and it is conserved in isolated systems. ")


def good_question(i, topic="concept"):
    return {"question": f"Which statement about {topic} number {i} is correct according to the text?",
            "options": [f"Correct answer {i}", f"Wrong A {i}", f"Wrong B {i}", f"Wrong C {i}"],
            "answer_index": 0, "difficulty": ["easy", "medium", "hard"][i % 3],
            "explanation": f"The passage supports answer {i}."}
