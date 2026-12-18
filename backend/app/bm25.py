"""Local keyword retrieval (BM25). Always available: needs no model and no network."""
import math
import re
import threading
from collections import Counter

from . import db

_TOKEN = re.compile(r"\w+", re.UNICODE)
_STOP = frozenset("a an and are as at be by for from has have in is it its of on or that the this to was were will with what which who how why when do does did into than then they their there these those you your can could should would about".split())
K1, B = 1.5, 0.75
_cache = {}
_lock = threading.Lock()


def tokenize(text):
    return [t for t in _TOKEN.findall(text.lower()) if len(t) > 1 and t not in _STOP]


class BM25Index:
    def __init__(self, chunk_ids, texts):
        self.chunk_ids = list(chunk_ids)
        self.tf = [Counter(tokenize(t)) for t in texts]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1.0
        df = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(self.tf)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.post = {}
        for i, c in enumerate(self.tf):
            for t in c:
                self.post.setdefault(t, []).append(i)

    def search(self, query, k):
        scores = {}
        for t in set(tokenize(query)):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i in self.post[t]:
                f = self.tf[i][t]
                scores[i] = scores.get(i, 0.0) + idf * f * (K1 + 1) / (f + K1 * (1 - B + B * self.len[i] / self.avg))
        top = sorted(scores.items(), key=lambda kv: -kv[1])[:k]
        return [(self.chunk_ids[i], s) for i, s in top]


def get(source_id):
    with _lock:
        if source_id in _cache:
            return _cache[source_id]
    rows = db.all_("SELECT id, text FROM chunks WHERE source_id=? ORDER BY idx", (source_id,))
    idx = BM25Index([r["id"] for r in rows], [r["text"] for r in rows])
    with _lock:
        _cache[source_id] = idx
    return idx


def drop(source_id):
    with _lock:
        _cache.pop(source_id, None)


def clear():
    with _lock:
        _cache.clear()
