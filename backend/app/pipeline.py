"""Source processing: extract -> chunk -> embed -> store -> index. Never reports 'ready' on failure."""
import logging

import numpy as np

from . import bm25, chunking, db, embeddings, extract, vectorstore
from .config import settings
from .errors import AppError

log = logging.getLogger("studygen.pipeline")


def _drop_indexes(source_id):
    vectorstore.drop_source(source_id)
    bm25.drop(source_id)


def _fail(source_id, message):
    _drop_indexes(source_id)
    with db.conn() as c:
        c.execute("DELETE FROM chunks WHERE source_id=?", (source_id,))
        c.execute(
            "UPDATE sources SET status='failed', error=?, chunk_count=0, processed_at=? WHERE id=?",
            (message, db.now(), source_id),
        )


def process_source(source_id: int):
    try:
        row = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
        if not row:
            return
        db.run("UPDATE sources SET status='processing', error=NULL WHERE id=?", (source_id,))
        _drop_indexes(source_id)
        path = settings.uploads_dir / row["stored_name"]
        if not path.exists():
            raise AppError(422, "The stored file is missing. Delete this source and upload it again.")
        pages, page_count = extract.extract(path, row["ext"])
        chunks = chunking.chunk_pages(pages)
        if not chunks:
            raise extract.ExtractionError("No usable text could be extracted from this file.")
        # Dense vectors need the local model; if it cannot load (e.g. first run offline) the file is
        # still indexed for keyword search and flagged so a later Retry adds the vectors.
        dense = embeddings.embedder.wait_ready()
        vecs = embeddings.embedder.embed_passages([c["text"] for c in chunks]) if dense else None
        tag = embeddings.embedder.tag() if dense else "bm25-only"
        with db.conn() as c:
            if not c.execute("SELECT 1 FROM sources WHERE id=?", (source_id,)).fetchone():
                return  # deleted while processing
            c.execute("DELETE FROM chunks WHERE source_id=?", (source_id,))
            c.executemany(
                "INSERT INTO chunks(source_id, notebook_id, idx, page, text, embedding, dim) VALUES(?,?,?,?,?,?,?)",
                [
                    (source_id, row["notebook_id"], i, ch["page"], ch["text"],
                     np.asarray(vecs[i], dtype="float32").tobytes() if dense else b"", int(vecs.shape[1]) if dense else 0)
                    for i, ch in enumerate(chunks)
                ],
            )
            c.execute(
                "UPDATE sources SET status='ready', error=NULL, page_count=?, chunk_count=?, char_count=?, "
                "embed_model=?, processed_at=? WHERE id=?",
                (page_count or len({ch['page'] for ch in chunks if ch['page']}), len(chunks),
                 sum(len(ch['text']) for ch in chunks), tag, db.now(), source_id),
            )
        vectorstore.rebuild_source(source_id)
        bm25.drop(source_id)
        log.info("source ready id=%s chunks=%s", source_id, len(chunks))
    except AppError as e:
        log.warning("source failed id=%s reason=%s", source_id, e.message)
        _fail(source_id, e.message)
    except Exception:
        log.exception("source processing crashed id=%s", source_id)
        _fail(source_id, "Processing failed unexpectedly. Press Retry; if it keeps failing, check the backend log.")
