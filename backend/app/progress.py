"""Learning analytics, XP/levels and achievements - all derived from REAL saved activity
(activity log + study_sessions). Nothing is estimated or randomly generated."""
import math
from datetime import datetime, timedelta, timezone

from . import db
from .study import MIN_SESSION_SECONDS

ACHIEVEMENTS = [
    ("first_notebook", "First Notebook", "Created your first notebook."),
    ("first_session", "First Study Session", "Completed a focused study session."),
    ("first_question", "Curious Mind", "Asked your first question about your material."),
    ("first_quiz", "First Quiz Completed", "Finished a quiz."),
    ("perfect_quiz", "First Perfect Quiz", "Scored 100% on a quiz."),
    ("quiz_explorer", "Quiz Explorer", "Completed 5 quizzes."),
    ("quiz_master", "Quiz Master", "Completed 10 quizzes with an 80% average or better."),
    ("revision_explorer", "Revision Explorer", "Reviewed your first revision note."),
    ("revision_champion", "Revision Champion", "Reviewed revision notes for 5 documents."),
    ("streak_3", "3-Day Streak", "Studied on 3 days in a row."),
    ("streak_7", "7-Day Streak", "Studied on 7 days in a row."),
    ("study_5h", "5 Hours of Study", "Reached 5 hours of active study time."),
]
LEVEL_TITLES = ["Newcomer", "Curious Mind", "Diligent Learner", "Scholar", "Researcher", "Academic", "Master", "Luminary"]
XP_BASE = 60


def level_info(xp):
    level = 1 + int(math.sqrt(xp / XP_BASE))
    floor_xp, next_xp = XP_BASE * (level - 1) ** 2, XP_BASE * level ** 2
    return {"level": level, "title": LEVEL_TITLES[min(level - 1, len(LEVEL_TITLES) - 1)], "xp": xp,
            "level_floor_xp": floor_xp, "next_level_xp": next_xp,
            "progress": round((xp - floor_xp) / (next_xp - floor_xp), 3)}


def _streaks(days, today):
    streak = 0
    cur = today if today in days else today - timedelta(days=1)
    while cur in days:
        streak += 1
        cur -= timedelta(days=1)
    longest = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        longest, prev = max(longest, run), d
    return streak, longest


def compute_stats(user_id, tz=0):
    off = timedelta(minutes=max(-840, min(840, int(tz))))
    now = datetime.now(timezone.utc)
    today = (now + off).date()
    today_s = today.isoformat()
    acts = db.all_("SELECT kind, notebook_id, meta, created_at FROM activity WHERE user_id=? ORDER BY id", (user_id,))
    sess = db.all_("SELECT s.*, n.title AS nb_title FROM study_sessions s LEFT JOIN notebooks n ON n.id=s.notebook_id "
                   "WHERE s.user_id=? ORDER BY s.id", (user_id,))

    counts, docs, reviewed, quiz_pcts, quiz_hist, days = {}, set(), set(), [], [], set()
    per_nb = {}
    def nb_row(nid, title):
        return per_nb.setdefault(nid, {"notebook_id": nid, "title": title or "Deleted notebook",
                                       "study_seconds": 0, "questions": 0, "quizzes": 0, "notes_reviewed": 0})
    titles = {r["id"]: r["title"] for r in db.all_("SELECT id, title FROM notebooks WHERE user_id=?", (user_id,))}
    for a in acts:
        k, meta = a["kind"], db.jload(a["meta"], {}) or {}
        counts[k] = counts.get(k, 0) + 1
        days.add((datetime.fromisoformat(a["created_at"]) + off).date())
        for sid in meta.get("source_ids", []) + ([meta["source_id"]] if "source_id" in meta else []):
            docs.add(sid)
        if k == "note_reviewed":
            reviewed.add(meta.get("source_id"))
        nid = a["notebook_id"]
        if nid is not None and nid in titles:
            row = nb_row(nid, titles[nid])
            if k == "question": row["questions"] += 1
            if k == "quiz_submitted": row["quizzes"] += 1
            if k == "note_reviewed": row["notes_reviewed"] += 1
        if k == "quiz_submitted" and meta.get("total"):
            pct = 100.0 * meta.get("score", 0) / meta["total"]
            quiz_pcts.append(pct)
            quiz_hist.append({"date": (datetime.fromisoformat(a["created_at"]) + off).date().isoformat(), "percent": round(pct, 1)})

    total_s = week_s = today_secs = n_sessions = 0
    by_day = {}
    week_start = (today - timedelta(days=6)).isoformat()
    for s in sess:
        sec = s["seconds"]
        total_s += sec
        by_day[s["local_date"]] = by_day.get(s["local_date"], 0) + sec
        if s["local_date"] == today_s: today_secs += sec
        if s["local_date"] >= week_start: week_s += sec
        if sec >= MIN_SESSION_SECONDS: n_sessions += 1
        if sec >= 60: days.add(datetime.fromisoformat(s["local_date"]).date())
        if s["notebook_id"] in titles:
            nb_row(s["notebook_id"], titles[s["notebook_id"]])["study_seconds"] += sec
        elif sec:
            nb_row(None, "Deleted notebooks")["study_seconds"] += sec
    for nid, t in titles.items():
        nb_row(nid, t)

    streak, longest = _streaks(days, today)
    last14 = [{"date": (today - timedelta(days=i)).isoformat(), "seconds": by_day.get((today - timedelta(days=i)).isoformat(), 0)} for i in range(13, -1, -1)]
    avg = round(sum(quiz_pcts) / len(quiz_pcts), 1) if quiz_pcts else None
    quiz_right = sum((db.jload(a["meta"], {}) or {}).get("score", 0) for a in acts if a["kind"] == "quiz_submitted")
    xp = (counts.get("question", 0) * 10 + counts.get("quiz_submitted", 0) * 30 + quiz_right * 2 + counts.get("note_generated", 0) * 15
          + len(reviewed) * 10 + counts.get("source_uploaded", 0) * 5 + counts.get("notebook_created", 0) * 20 + (total_s // 60) * 2)
    nb_count = db.one("SELECT COUNT(*) n FROM notebooks WHERE user_id=?", (user_id,))["n"]
    recent = [{"notebook": s["nb_title"] or "Deleted notebook", "section": s["section"], "date": s["local_date"],
               "started_at": s["started_at"], "seconds": s["seconds"]}
              for s in reversed(sess) if s["seconds"] >= MIN_SESSION_SECONDS][:8]
    return {
        "today_seconds": today_secs, "week_seconds": week_s, "total_seconds": total_s, "sessions": n_sessions,
        "current_streak": streak, "longest_streak": longest, "active_days": len(days),
        "last_14_days": last14, "last_7_days": last14[-7:],
        "notebooks": nb_count, "notebooks_created": counts.get("notebook_created", 0),
        "documents_studied": len(docs), "sources_uploaded": counts.get("source_uploaded", 0),
        "questions_asked": counts.get("question", 0), "quizzes_taken": counts.get("quiz_submitted", 0),
        "average_quiz_percent": avg, "best_quiz_percent": round(max(quiz_pcts), 1) if quiz_pcts else None,
        "perfect_quizzes": sum(1 for p in quiz_pcts if p >= 100), "recent_quizzes": quiz_hist[-10:],
        "notes_generated": counts.get("note_generated", 0), "notes_reviewed": len(reviewed),
        "by_notebook": sorted(per_nb.values(), key=lambda r: -r["study_seconds"]),
        "recent_sessions": recent, "xp": xp, "level": level_info(xp),
    }


def _earned(st):
    return {
        "first_notebook": st["notebooks_created"] >= 1, "first_session": st["sessions"] >= 1,
        "first_question": st["questions_asked"] >= 1, "first_quiz": st["quizzes_taken"] >= 1,
        "perfect_quiz": st["perfect_quizzes"] >= 1, "quiz_explorer": st["quizzes_taken"] >= 5,
        "quiz_master": st["quizzes_taken"] >= 10 and (st["average_quiz_percent"] or 0) >= 80,
        "revision_explorer": st["notes_reviewed"] >= 1, "revision_champion": st["notes_reviewed"] >= 5,
        "streak_3": st["longest_streak"] >= 3, "streak_7": st["longest_streak"] >= 7,
        "study_5h": st["total_seconds"] >= 5 * 3600,
    }


def evaluate(user_id, tz=0):
    """Unlock any newly earned achievements (idempotent). Returns the list unlocked just now."""
    earned = _earned(compute_stats(user_id, tz))
    meta = {k: (t, d) for k, t, d in ACHIEVEMENTS}
    new = []
    with db.conn() as c:
        for key, ok in earned.items():
            if ok and c.execute("INSERT OR IGNORE INTO achievements(user_id,key,unlocked_at) VALUES(?,?,?)", (user_id, key, db.now())).rowcount:
                new.append({"key": key, "title": meta[key][0], "description": meta[key][1]})
    return new


def overview(user_id, tz=0):
    new = evaluate(user_id, tz)  # keeps the profile consistent even if a trigger was missed
    stats = compute_stats(user_id, tz)
    got = {r["key"]: r["unlocked_at"] for r in db.all_("SELECT key, unlocked_at FROM achievements WHERE user_id=?", (user_id,))}
    return {"stats": stats, "newly_unlocked": new,
            "achievements": [{"key": k, "title": t, "description": d, "unlocked": k in got, "unlocked_at": got.get(k)} for k, t, d in ACHIEVEMENTS]}
