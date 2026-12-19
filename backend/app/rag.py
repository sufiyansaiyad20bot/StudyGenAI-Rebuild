"""Notebook RAG. Retrieval is local (hybrid BM25 + vectors). DOCUMENT EVIDENCE is the retrieved text
copied verbatim by the server, so the model can never fabricate a quotation; only the explanation is
generated. The explanation is streamed token by token."""
import logging

from . import llm, retrieval
from .errors import AppError

log = logging.getLogger("studygen.rag")
MARK = "###META"

SYSTEM = """You are Study Gen AI, a calm, encouraging study tutor. Answer ONLY from the numbered document passages provided.
Reader level: {level}.
Rules:
- Never use outside knowledge for facts. If the passages do not contain enough information, say what is missing.
- Write the EXPLANATION in your own words as plain text. Refer to passages as [E1], [E2]. Never present your wording as a quotation from the document and never invent quotes, page numbers or file names.
- After the explanation, on a new line, write exactly {mark} followed by ONE JSON object:
  {{"enough_evidence": true or false, "used": [passage numbers that support the explanation], "follow_ups": [up to 3 short follow-up questions]}}"""

NO_EVIDENCE = ("I couldn't find anything in the selected sources that relates to that question, so I can't answer it "
               "from your documents. Try rephrasing, or select more sources.")


def _excerpt(text, limit=900):
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def _public(p, ref, supports):
    return {"ref": ref, "source_id": p["source_id"], "filename": p["filename"], "page": p["page"],
            "text": _excerpt(p["text"]), "score": p["score"], "match": p["match"], "supports_answer": supports}


def build_messages(level, passages, question, history):
    ctx = "\n\n".join(f"[E{i}] (file: {p['filename']}, page: {p['page'] or 'n/a'})\n{_excerpt(p['text'], 1100)}" for i, p in enumerate(passages, 1))
    msgs = [{"role": "system", "content": SYSTEM.format(level=level, mark=MARK)}]
    for m in history[-6:]:
        msgs.append({"role": m["role"], "content": m["content"][:1500]})
    msgs.append({"role": "user", "content": f"Document passages:\n{ctx}\n\nQuestion: {question}"})
    return msgs


def stream_answer(level, source_ids, question, history):
    """Yields {'type': 'evidence'|'token'|'final', ...}. 'final' carries the complete saved result."""
    query = question
    if len(question) < 40:  # short follow-up: add the previous question for retrieval context
        prev = [m for m in history if m["role"] == "user"]
        if prev:
            query = prev[-1]["content"] + " " + question
    passages = retrieval.retrieve(source_ids, query)
    if not passages:
        yield {"type": "final", "result": {"content": NO_EVIDENCE, "evidence": [], "follow_ups": [], "enough_evidence": False}}
        return
    yield {"type": "evidence", "evidence": [_public(p, f"E{i}", None) for i, p in enumerate(passages[:3], 1)]}

    full, sent = "", 0
    for delta in llm.stream(build_messages(level, passages, question, history), temperature=0.2):
        full += delta
        idx = full.find(MARK)
        safe = idx if idx != -1 else max(sent, len(full) - (len(MARK) - 1))  # hold back a possible partial marker
        if safe > sent:
            yield {"type": "token", "text": full[sent:safe]}
            sent = safe
    idx = full.find(MARK)
    explanation = (full[:idx] if idx != -1 else full).strip()
    if idx == -1 and len(full) > sent:
        yield {"type": "token", "text": full[sent:]}
    if not explanation:
        raise llm.LLMError(502, "The AI returned an empty answer. Please try again.", "bad_output")
    meta = {}
    if idx != -1:
        try:
            meta = llm.parse_json(full[idx + len(MARK):])
        except AppError:
            meta = {}
    enough = meta.get("enough_evidence") if isinstance(meta.get("enough_evidence"), bool) else None
    used = []
    for u in meta.get("used") or []:
        try:
            n = int(u)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(passages) and n not in used:
            used.append(n)
    # When the AI says there is not enough evidence, do not return retrieved
    # passages as supporting the answer — they are only "closest matches," not relevant.
    if enough is False:
        used = []
    if not used and enough is not False:
        used = list(range(1, min(3, len(passages)) + 1))
    follow = [str(f).strip() for f in (meta.get("follow_ups") or []) if str(f).strip()][:3]
    evidence = [_public(passages[n - 1], f"E{n}", enough) for n in used]
    yield {"type": "final", "result": {"content": explanation, "evidence": evidence, "follow_ups": follow, "enough_evidence": enough}}
