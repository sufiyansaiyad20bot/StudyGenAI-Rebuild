"""Local embeddings with FastEmbed (ONNX Runtime, CPU only, no PyTorch, no API).
Default model: BAAI/bge-small-en-v1.5 - 384 dimensions, ~130 MB download once, fast on CPU.
The model loads once in a background thread at startup and is reused for every request."""
import logging
import threading

import numpy as np

from .config import settings

log = logging.getLogger("studygen.embed")


def _normalize(m):
    m = np.asarray(m, dtype="float32")
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


class LocalEmbedder:
    def __init__(self):
        self._model = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self.state = "idle"  # idle | loading | ready | unavailable
        self.error = ""

    def load(self):
        with self._lock:
            if self.state in ("ready", "loading"):
                return
            self.state = "loading"
        try:
            from fastembed import TextEmbedding

            model = TextEmbedding(model_name=settings.EMBED_MODEL, cache_dir=str(settings.models_dir) if not settings.EMBED_CACHE_DIR else settings.EMBED_CACHE_DIR)
            list(model.embed(["warm up"]))
            self._model = model
            self.state, self.error = "ready", ""
            log.info("embedding model ready model=%s", settings.EMBED_MODEL)
        except Exception as e:  # missing package, no internet on first run, unsupported model ...
            self.state = "unavailable"
            self.error = f"{type(e).__name__}: {str(e)[:200]}"
            log.warning("embedding model unavailable (%s) - keyword search only", self.error)
        finally:
            self._ready.set()

    def start_background_load(self):
        if self.state == "idle":
            threading.Thread(target=self.load, name="embed-load", daemon=True).start()

    def wait_ready(self, timeout=300):
        if self.state == "idle":
            self.start_background_load()
        self._ready.wait(timeout)
        return self.available()

    def available(self) -> bool:
        return self.state == "ready"

    @property
    def dimension(self) -> int:
        if self._model is None:
            return 0
        try:
            return int(self._model.embedding_size)
        except Exception:
            try:
                return len(next(iter(self._model.embed(["probe"]))))
            except Exception:
                return 0

    def tag(self) -> str:
        return f"fastembed:{settings.EMBED_MODEL}" if self.available() else "bm25-only"

    def embed_passages(self, texts):
        out = np.vstack([np.asarray(list(self._model.embed(texts[i:i + settings.EMBED_BATCH])), dtype="float32")
                         for i in range(0, len(texts), settings.EMBED_BATCH)])
        return _normalize(out)

    def embed_query(self, text):
        try:
            v = list(self._model.query_embed(text))[0]
        except AttributeError:
            v = list(self._model.embed([text]))[0]
        return _normalize(np.asarray(v, dtype="float32").reshape(1, -1))[0]


embedder = LocalEmbedder()
