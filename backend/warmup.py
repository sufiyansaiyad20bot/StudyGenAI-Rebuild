r"""First-time setup: download and load the local embedding model so that
documents get real semantic (vector) search instead of keyword-only search.

Run from backend\ with:  venv\Scripts\python.exe warmup.py

If the model cannot download (offline, blocked, etc.) this exits non-zero
but the app still works — keyword search remains available and Retry on each
source will add vectors once the model is available.
"""

import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("warmup")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import settings
from app import embeddings, db, vectorstore


def main() -> int:
    # 1. Make sure the database schema exists.
    db.init_db()
    log.info("database ready at %s", settings.db_path)

    # 2. Force-load the local embedding model (downloads ~130 MB on first run).
    e = embeddings.embedder
    log.info("embedding model: %s", settings.EMBED_MODEL)
    e.start_background_load()
    ok = e.wait_ready(timeout=300)  # up to 5 minutes

    if ok:
        log.info("embedding model loaded — tag=%s dim=%s vectors=%s", e.tag(), e.dimension, vectorstore.backend_name())
        print("\nWarmup complete. Local semantic search is ready.")
        return 0

    log.error("embedding model could not load: %s", e.error or "unknown")
    print("\nWarmup finished but the local model could not load.")
    print("The app still works with keyword-only search.")
    print("Run setup.bat again while online, then press Retry on each source.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
