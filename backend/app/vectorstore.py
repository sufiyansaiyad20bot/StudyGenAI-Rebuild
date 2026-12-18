"""One persistent FAISS index per source (files in data/indexes). Embeddings are also stored
in SQLite, so a missing/stale index file is rebuilt automatically. Falls back to numpy if
faiss is not installed. Per-source indexes make source selection and deletion exact."""
import logging
import threading
from pathlib import Path

import numpy as np

from . import db
from .config import settings

log = logging.getLogger("studygen.vectors")

try:
    import faiss  # type: ignore
except Exception:  # pragma: no cover - depends on environment
    faiss = None

_cache = {}
_lock = threading.Lock()


def backend_name() -> str:
    return "faiss" if faiss is not None else "numpy-fallback"


def _path(source_id) -> Path:
    return settings.indexes_dir / f"source_{int(source_id)}.faiss"


class _Index:
    def __init__(self, chunk_ids, mat, source_id, persist=True):
        self.chunk_ids = list(chunk_ids)
        self.mat = np.ascontiguousarray(mat, dtype="float32")
        self.faiss = None
        if faiss is not None and len(self.chunk_ids):
            self.faiss = self._load_or_build(source_id, persist)

    def _load_or_build(self, source_id, persist):
        p = _path(source_id)
        try:
            if p.exists():
                idx = faiss.read_index(str(p))
                if idx.ntotal == len(self.chunk_ids) and idx.d == self.mat.shape[1]:
                    return idx
        except Exception:
            log.warning("faiss index unreadable, rebuilding source=%s", source_id)
        idx = faiss.IndexFlatIP(self.mat.shape[1])
        idx.add(self.mat)
        if persist:
            try:
                faiss.write_index(idx, str(p))
            except Exception:
                log.warning("could not persist faiss index source=%s", source_id)
        return idx

    def search(self, q, k):
        n = len(self.chunk_ids)
        if n == 0:
            return []
        k = min(k, n)
        if self.faiss is not None:
            scores, pos = self.faiss.search(q.reshape(1, -1).astype("float32"), k)
            return [(self.chunk_ids[i], float(s)) for s, i in zip(scores[0], pos[0]) if i >= 0]
        scores = self.mat @ q.astype("float32")
        top = np.argsort(-scores)[:k]
        return [(self.chunk_ids[i], float(scores[i])) for i in top]


def _load(source_id, model):
    key = (source_id, model)
    with _lock:
        if key in _cache:
            return _cache[key]
    rows = db.all_(
        "SELECT c.id, c.embedding, c.dim FROM chunks c JOIN sources s ON s.id=c.source_id "
        "WHERE c.source_id=? AND s.embed_model=? ORDER BY c.idx",
        (source_id, model),
    )
    if rows:
        mat = np.vstack([np.frombuffer(r["embedding"], dtype="float32") for r in rows])
    else:
        mat = np.zeros((0, 1), dtype="float32")
    index = _Index([r["id"] for r in rows], mat, source_id)
    with _lock:
        _cache[key] = index
    return index


def drop_source(source_id):
    """Remove all cached/persisted index data for a source."""
    with _lock:
        for k in [k for k in _cache if k[0] == source_id]:
            _cache.pop(k, None)
    try:
        _path(source_id).unlink(missing_ok=True)
    except OSError:
        log.warning("could not delete index file source=%s", source_id)


def rebuild_source(source_id):
    """Drop any cached/persisted index, then rebuild it from the chunk embeddings
    stored in SQLite so vectors survive restarts and index-file loss."""
    drop_source(source_id)
    try:
        row = db.one("SELECT embed_model FROM sources WHERE id=?", (source_id,))
        model = row["embed_model"] if row else None
    except Exception:
        model = None
    if not model:
        return
    # Keyword-only sources (no embedder) store empty embeddings - skip building a degenerate index.
    try:
        n = db.one("SELECT COUNT(*) AS c FROM chunks WHERE source_id=? AND embedding IS NOT NULL AND length(embedding) > 0", (source_id,))["c"]
    except Exception:
        n = 0
    if not n:
        log.info("rebuild_source source=%s skipped (no stored embeddings)", source_id)
        return
    try:
        _load(source_id, model)  # builds from SQLite embeddings and persists the faiss file
    except Exception as e:
        log.warning("could not rebuild index source=%s: %s", source_id, e)


def search(source_ids, qvec, k, model):
    """Top-k (chunk_id, score) across the given sources."""
    hits = []
    for sid in source_ids:
        hits.extend(_load(sid, model).search(qvec, k))
    hits.sort(key=lambda h: -h[1])
    return hits[:k]
