"""Hybrid local retrieval: BM25 keyword ranking + dense FAISS vector ranking, merged with
Reciprocal Rank Fusion. Everything here runs on the user's machine."""
import logging

from . import bm25, db, embeddings, vectorstore
from .config import settings

log = logging.getLogger("studygen.retrieval")
RRF_K = 60


def _rank_list(hits_by_source):
    """Merge per-source (chunk_id, score) lists; scores are normalised per source so they compare."""
    merged = []
    for hits in hits_by_source:
        if not hits:
            continue
        top = max(s for _, s in hits) or 1.0
        merged.extend((cid, s / top, s) for cid, s in hits)
    merged.sort(key=lambda x: -x[1])
    return merged


def retrieve(source_ids, query, k=None):
    k = k or settings.TOP_K
    n = settings.CANDIDATES
    marks = ",".join("?" * len(source_ids))
    srcs = db.all_(f"SELECT id, embed_model FROM sources WHERE id IN ({marks}) AND status='ready'", tuple(source_ids))
    dense_ids = [s["id"] for s in srcs if embeddings.embedder.available() and s["embed_model"] == embeddings.embedder.tag()]

    kw = _rank_list([bm25.get(s["id"]).search(query, n) for s in srcs])[:n]
    dense_raw = {}
    dn = []
    if dense_ids:
        qv = embeddings.embedder.embed_query(query)
        dn = [(cid, sc) for cid, sc in vectorstore.search(dense_ids, qv, n, embeddings.embedder.tag())]
        dense_raw = dict(dn)

    fused = {}
    for rank, (cid, _, _) in enumerate(kw):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    for rank, (cid, _) in enumerate(dn):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    bm_raw = {cid: raw for cid, _, raw in kw}

    # relevance gate: a passage must share keywords with the question OR be clearly similar in meaning.
    keep = [cid for cid in fused if bm_raw.get(cid, 0) > 0 or dense_raw.get(cid, 0) >= settings.MIN_DENSE]
    keep.sort(key=lambda c: -fused[c])
    keep = keep[:k]
    if not keep:
        return []
    rows = db.all_(
        f"SELECT c.id, c.page, c.text, s.id AS source_id, s.filename FROM chunks c JOIN sources s ON s.id=c.source_id "
        f"WHERE c.id IN ({','.join('?' * len(keep))})", tuple(keep))
    by_id = {r["id"]: r for r in rows}
    out = []
    for cid in keep:
        r = by_id.get(cid)
        if r:
            out.append({"chunk_id": cid, "source_id": r["source_id"], "filename": r["filename"], "page": r["page"],
                        "text": r["text"], "score": round(fused[cid], 4),
                        "match": "keyword+meaning" if cid in bm_raw and cid in dense_raw else ("meaning" if cid in dense_raw else "keyword")})
    return out
