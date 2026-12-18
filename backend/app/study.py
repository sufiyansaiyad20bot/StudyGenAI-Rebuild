"""Active study-time tracking. The browser sends a heartbeat only while the student is actually
interacting (see frontend/src/study.js); the SERVER decides how much time to credit:
 - never more than MAX_CREDIT seconds per heartbeat, and never more than the real time elapsed
 - heartbeats closer than MIN_GAP seconds are ignored (two open tabs cannot double count)
 - a gap longer than SESSION_GAP seconds, a different notebook or a new local day starts a new session,
   and the idle gap is not credited."""
from datetime import datetime, timedelta, timezone

from . import db, repo

SECTIONS = ("sources", "ask", "quizzes", "revision")
MAX_CREDIT = 20
MIN_GAP = 8
SESSION_GAP = 45
MIN_SESSION_SECONDS = 30  # shorter sessions are noise: not counted as a "study session"


def local_date(dt, tz_offset_minutes):
    off = max(-840, min(840, int(tz_offset_minutes)))
    return (dt + timedelta(minutes=off)).date().isoformat()


def heartbeat(user_id, notebook_id, section, tz_offset_minutes=0, now=None):
    repo.get_notebook(user_id, notebook_id)  # ownership check
    section = section if section in SECTIONS else "sources"
    now = now or datetime.now(timezone.utc)
    ld = local_date(now, tz_offset_minutes)
    stamp = now.isoformat(timespec="seconds")
    with db.conn() as c:
        cur = c.execute("SELECT * FROM study_sessions WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        if cur and cur["notebook_id"] == notebook_id and cur["local_date"] == ld:
            gap = (now - datetime.fromisoformat(cur["last_active_at"])).total_seconds()
            if 0 <= gap <= SESSION_GAP:
                if gap >= MIN_GAP:
                    c.execute("UPDATE study_sessions SET seconds=seconds+?, last_active_at=?, section=? WHERE id=?",
                              (int(min(gap, MAX_CREDIT)), stamp, section, cur["id"]))
                return _today(c, user_id, ld)
        c.execute("INSERT INTO study_sessions(user_id,notebook_id,section,local_date,started_at,last_active_at,seconds) VALUES(?,?,?,?,?,?,0)",
                  (user_id, notebook_id, section, ld, stamp, stamp))
        return _today(c, user_id, ld)


def _today(c, user_id, ld):
    return c.execute("SELECT COALESCE(SUM(seconds),0) AS s FROM study_sessions WHERE user_id=? AND local_date=?", (user_id, ld)).fetchone()["s"]
