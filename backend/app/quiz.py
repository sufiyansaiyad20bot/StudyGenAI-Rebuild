"""Quiz generation: exactly 15 validated MCQs, built from batches of passages (never a whole book)."""
import logging
import random
import re
from concurrent.futures import ThreadPoolExecutor

from . import db, llm
from .errors import AppError, not_found

log = logging.getLogger("studygen.quiz")

TOTAL = 15
BATCHES = 3
PER_BATCH = 6
MAX_REPAIR_ROUNDS = 4
CHUNKS_PER_BATCH = 6

SYSTEM = """You write multiple-choice exam questions for students using ONLY the passages given.
Each question must be answerable from the passages alone, test a different concept, and have exactly 4 plausible options with exactly ONE correct option.
Do not write questions about the file, page numbers or formatting. Write a short explanation of why the answer is correct, based on the passages.
Reply with ONLY JSON: {"questions":[{"question":str,"options":[str,str,str,str],"answer_index":0-3,"difficulty":"easy|medium|hard","explanation":str}]}"""


def _norm(s):
    return set(re.findall(r"\w+", s.lower()))


def _similar(a, b):
    A, B = _norm(a), _norm(b)
    return bool(A and B) and len(A & B) / len(A | B) > 0.75


def validate_question(raw):
    """Returns a clean question dict or None."""
    if not isinstance(raw, dict):
        return None
    q = str(raw.get("question") or raw.get("q") or "").strip()
    opts = raw.get("options")
    expl = str(raw.get("explanation") or "").strip()
    if len(q) < 10 or not isinstance(opts, list) or len(opts) != 4 or not expl:
        return None
    opts = [re.sub(r"^\s*[A-Da-d][\)\.:]\s+", "", str(o)).strip() for o in opts]
    if any(not o for o in opts) or len({o.lower() for o in opts}) != 4:
        return None
    ans = raw.get("answer_index", raw.get("answer"))
    if isinstance(ans, str):
        a = ans.strip()
        if len(a) == 1 and a.upper() in "ABCD":
            ans = "ABCD".index(a.upper())
        elif a.isdigit():
            ans = int(a)
        else:
            m = [i for i, o in enumerate(opts) if o.lower() == a.lower()]
            ans = m[0] if len(m) == 1 else None
    if isinstance(ans, bool) or not isinstance(ans, int) or not 0 <= ans <= 3:
        return None
    diff = str(raw.get("difficulty", "medium")).lower()
    return {"q": q, "options": opts, "answer": ans, "explanation": expl,
            "difficulty": diff if diff in ("easy", "medium", "hard") else "medium"}


def _sample_chunks(source_ids, n):
    """Evenly spaced chunks across the selected sources (proportional, at least 2 each)."""
    per_source = []
    total = 0
    for sid in source_ids:
        rows = db.all_("SELECT id, text FROM chunks WHERE source_id=? ORDER BY idx", (sid,))
        per_source.append(rows)
        total += len(rows)
    if total == 0:
        raise AppError(400, "The selected sources have no indexed text.", "no_sources")
    picked = []
    for rows in per_source:
        if not rows:
            continue
        take = max(2, round(n * len(rows) / total))
        take = min(take, len(rows))
        step = len(rows) / take
        offset = random.random() * step  # different sample each generation
        for i in range(take):
            picked.append(rows[min(len(rows) - 1, int(offset + i * step) % len(rows))]["text"])
    random.shuffle(picked)
    return picked[:n]


def _ask(passages, count, avoid):
    ctx = "\n\n".join(f"[P{i}] {t}" for i, t in enumerate(passages, 1))
    avoid_txt = ""
    if avoid:
        avoid_txt = "\nDo NOT repeat these existing questions or concepts:\n- " + "\n- ".join(a[:140] for a in avoid[-25:])
    user = (f"Passages:\n{ctx}\n{avoid_txt}\n\nWrite {count} questions with a mix of easy, medium and hard.")
    data = llm.complete_json([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                             temperature=0.5, max_tokens=3500)
    qs = data.get("questions")
    return qs if isinstance(qs, list) else []


def generate_questions(source_ids):
    pool = _sample_chunks(source_ids, BATCHES * CHUNKS_PER_BATCH)
    batches = [pool[b::BATCHES] or pool for b in range(BATCHES)]
    accepted, errors = [], []

    def accept(raw_list, bucket, existing):
        for raw in raw_list:
            q = validate_question(raw)
            if q and not any(_similar(q["q"], e["q"]) for e in existing + bucket):
                bucket.append(q)

    def first_round(b):
        try:
            return _ask(batches[b], PER_BATCH, [])
        except AppError as e:
            errors.append(e)
            return []

    with ThreadPoolExecutor(max_workers=BATCHES) as ex:
        results = list(ex.map(first_round, range(BATCHES)))
    buckets = []
    for res in results:  # validate each batch separately, then interleave for variety
        bucket = []
        accept(res, bucket, [])
        buckets.append(bucket)
    i = 0
    while len(accepted) < TOTAL and any(buckets):
        bucket = buckets[i % BATCHES]
        i += 1
        if bucket:
            q = bucket.pop(0)
            if not any(_similar(q["q"], e["q"]) for e in accepted):
                accepted.append(q)

    rounds = 0
    while len(accepted) < TOTAL and rounds < MAX_REPAIR_ROUNDS:
        rounds += 1
        need = TOTAL - len(accepted)
        try:
            extra = _ask(random.sample(pool, min(len(pool), CHUNKS_PER_BATCH)), need + 2, [a["q"] for a in accepted])
        except AppError as e:
            errors.append(e)
            if e.code in ("not_configured", "invalid_key"):
                raise
            continue
        bucket = []
        accept(extra, bucket, accepted)
        accepted.extend(bucket[:need])
        log.info("quiz repair round=%s have=%s", rounds, len(accepted))

    if len(accepted) < TOTAL:
        for e in errors:
            if e.code in ("not_configured", "invalid_key", "rate_limited"):
                raise e
        raise AppError(502, f"The AI only produced {len(accepted)} valid questions out of {TOTAL}. Nothing was saved - please try again.", "quiz_incomplete")
    final = accepted[:TOTAL]
    for q in final:  # randomise where the correct option sits
        correct = q["options"][q["answer"]]
        random.shuffle(q["options"])
        q["answer"] = q["options"].index(correct)
    return final


def _public(row):
    qs = db.jload(row["questions"], [])
    out = {
        "id": row["id"], "created_at": row["created_at"], "source_ids": db.jload(row["source_ids"], []),
        "questions": [{"i": i, "q": q["q"], "options": q["options"], "difficulty": q["difficulty"]} for i, q in enumerate(qs)],
        "submitted": bool(row["submitted_at"]), "result": None,
    }
    if row["submitted_at"]:
        out["result"] = _result(qs, db.jload(row["answers"], {}))
    return out


def feedback(percent):
    if percent >= 90:
        return "Outstanding! You clearly know this material. Keep the momentum going."
    if percent >= 70:
        return "Great work! You're solid on most of this - review the ones you missed and you'll nail it."
    if percent >= 50:
        return "Good effort! You're getting there. Revisit the explanations below and try again."
    return "Every attempt teaches you something. Read the explanations, check your revision notes and try again - you've got this."


def _result(qs, answers):
    review, score = [], 0
    for i, q in enumerate(qs):
        sel = answers.get(str(i))
        ok = sel == q["answer"]
        score += ok
        review.append({"i": i, "q": q["q"], "options": q["options"], "answer": q["answer"], "selected": sel,
                       "correct": ok, "explanation": q["explanation"]})
    pct = round(100 * score / len(qs), 1) if qs else 0
    return {"score": score, "total": len(qs), "percent": pct, "feedback": feedback(pct), "review": review}


def create_quiz(user_id, nid, source_ids):
    questions = generate_questions(source_ids)
    assert len(questions) == TOTAL
    qid = db.run(
        "INSERT INTO quizzes(notebook_id,user_id,source_ids,questions,created_at) VALUES(?,?,?,?,?)",
        (nid, user_id, db.jdump(source_ids), db.jdump(questions), db.now()),
    )
    return _public(db.one("SELECT * FROM quizzes WHERE id=?", (qid,)))


def list_quizzes(user_id, nid):
    repo.get_notebook(user_id, nid)
    rows = db.all_(
        "SELECT * FROM quizzes WHERE notebook_id=? AND user_id=? ORDER BY id DESC",
        (nid, user_id),
    )
    return [_public(row) for row in rows]


def current_quiz(user_id, nid):
    row = db.one("SELECT * FROM quizzes WHERE notebook_id=? AND user_id=? ORDER BY id DESC LIMIT 1", (nid, user_id))
    return _public(row) if row else None


def submit(user_id, quiz_id, answers):
    row = db.one("SELECT * FROM quizzes WHERE id=? AND user_id=?", (quiz_id, user_id))
    if not row:
        raise not_found("Quiz")
    qs = db.jload(row["questions"], [])
    clean = {}
    for k, v in (answers or {}).items():
        try:
            i, a = int(k), int(v)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(qs) and 0 <= a <= 3:
            clean[str(i)] = a
    if len(clean) < len(qs):
        raise AppError(400, f"Please answer all {len(qs)} questions before submitting.", "incomplete")
    res = _result(qs, clean)
    db.run("UPDATE quizzes SET answers=?, score=?, submitted_at=? WHERE id=?",
           (db.jdump(clean), res["score"], db.now(), quiz_id))
    return row["notebook_id"], res
