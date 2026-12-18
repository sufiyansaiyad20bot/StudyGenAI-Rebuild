import json
import unittest
from datetime import datetime, timedelta, timezone

from helpers import TempEnv, make_user
from app import bm25, db, progress, repo, study
from app.errors import AppError

T0 = datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc)


def at(sec):
    return T0 + timedelta(seconds=sec)


class TestStudyTime(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.uid = make_user()
        self.nb = repo.create_notebook(self.uid, "Maths")["id"]

    def total(self):
        return db.one("SELECT COALESCE(SUM(seconds),0) s FROM study_sessions WHERE user_id=?", (self.uid,))["s"]

    def test_continuous_activity_is_credited(self):
        for i in range(0, 121, 15):  # heartbeat every 15 s for 2 minutes
            study.heartbeat(self.uid, self.nb, "ask", 0, now=at(i))
        self.assertEqual(self.total(), 120)
        self.assertEqual(db.one("SELECT COUNT(*) n FROM study_sessions")["n"], 1)

    def test_idle_gap_is_not_credited(self):
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(0))
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(15))      # +15
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(15 + 600))  # user left for 10 minutes
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(15 + 615))  # +15 in a NEW session
        self.assertEqual(self.total(), 30)  # the 10 idle minutes are not counted
        self.assertEqual(db.one("SELECT COUNT(*) n FROM study_sessions")["n"], 2)

    def test_two_tabs_cannot_double_count(self):
        for i in range(0, 61, 15):
            study.heartbeat(self.uid, self.nb, "ask", 0, now=at(i))
            study.heartbeat(self.uid, self.nb, "sources", 0, now=at(i + 2))  # second tab, 2 s later
        self.assertLessEqual(self.total(), 60)  # never more than real elapsed time

    def test_credit_per_beat_is_capped(self):
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(0))
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(40))  # within the session window but a long gap
        self.assertEqual(self.total(), study.MAX_CREDIT)

    def test_switching_notebook_and_midnight_start_new_sessions(self):
        nb2 = repo.create_notebook(self.uid, "Physics")["id"]
        study.heartbeat(self.uid, self.nb, "ask", 0, now=at(0))
        study.heartbeat(self.uid, nb2, "ask", 0, now=at(15))
        self.assertEqual(db.one("SELECT COUNT(*) n FROM study_sessions")["n"], 2)
        late = datetime(2026, 11, 2, 23, 59, 50, tzinfo=timezone.utc)
        study.heartbeat(self.uid, nb2, "ask", 0, now=late)
        study.heartbeat(self.uid, nb2, "ask", 0, now=late + timedelta(seconds=15))  # crosses UTC midnight
        dates = [r["local_date"] for r in db.all_("SELECT local_date FROM study_sessions ORDER BY id")]
        self.assertEqual(dates[-2:], ["2026-11-02", "2026-11-03"])
        # same instant is a different local day for a user in India (UTC+5:30)
        study.heartbeat(self.uid, nb2, "ask", 330, now=late + timedelta(seconds=60))
        self.assertEqual(db.one("SELECT local_date FROM study_sessions ORDER BY id DESC LIMIT 1")["local_date"], "2026-11-03")

    def test_cannot_track_someone_elses_notebook(self):
        other = make_user("o@x.com")
        with self.assertRaises(AppError) as cm:
            study.heartbeat(other, self.nb, "ask", 0, now=at(0))
        self.assertEqual(cm.exception.status, 404)

    def test_deleting_a_notebook_keeps_time_but_not_the_name(self):
        for i in range(0, 61, 15):
            study.heartbeat(self.uid, self.nb, "ask", 0, now=at(i))
        repo.delete_notebook(self.uid, self.nb)
        st = progress.compute_stats(self.uid)
        self.assertEqual(st["total_seconds"], 60)
        self.assertEqual(st["by_notebook"][0]["title"], "Deleted notebooks")


class TestProgress(TempEnv, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.uid = make_user()

    def beats(self, nb, start_dt, seconds):
        for i in range(0, seconds + 1, 15):
            study.heartbeat(self.uid, nb, "ask", 0, now=start_dt + timedelta(seconds=i))

    def test_full_flow_study_to_profile(self):
        """User studies -> activity recorded -> session saved -> analytics update -> profile shows correct numbers."""
        nb = repo.create_notebook(self.uid, "Biology")["id"]
        now = datetime.now(timezone.utc)
        self.beats(nb, now - timedelta(minutes=10), 300)           # 5 min of real activity today
        repo.log_activity(self.uid, "question", nb, {"source_ids": [7]})
        repo.log_activity(self.uid, "question", nb, {"source_ids": [7, 8]})
        repo.log_activity(self.uid, "quiz_submitted", nb, {"score": 15, "total": 15})
        repo.log_activity(self.uid, "quiz_submitted", nb, {"score": 9, "total": 15})
        repo.log_activity(self.uid, "note_reviewed", nb, {"source_id": 7})
        ov = progress.overview(self.uid)
        st = ov["stats"]
        self.assertEqual(st["total_seconds"], 300)
        self.assertEqual(st["today_seconds"], 300)
        self.assertEqual(st["week_seconds"], 300)
        self.assertEqual(st["sessions"], 1)
        self.assertEqual((st["questions_asked"], st["quizzes_taken"], st["notes_reviewed"], st["documents_studied"]), (2, 2, 1, 2))
        self.assertEqual(st["average_quiz_percent"], 80.0)
        self.assertEqual(st["perfect_quizzes"], 1)
        self.assertEqual(st["current_streak"], 1)
        row = st["by_notebook"][0]
        self.assertEqual((row["title"], row["study_seconds"], row["questions"], row["quizzes"]), ("Biology", 300, 2, 2))
        self.assertEqual(st["last_7_days"][-1]["seconds"], 300)
        self.assertEqual(st["recent_sessions"][0]["notebook"], "Biology")
        keys = {a["key"] for a in ov["achievements"] if a["unlocked"]}
        self.assertTrue({"first_notebook", "first_session", "first_question", "first_quiz", "perfect_quiz", "revision_explorer"} <= keys)
        self.assertNotIn("quiz_master", keys)
        # persisted, not recomputed from nothing: a second call unlocks nothing new
        self.assertEqual(progress.evaluate(self.uid), [])
        self.assertEqual(db.one("SELECT COUNT(*) n FROM achievements WHERE user_id=?", (self.uid,))["n"], len(keys))

    def test_xp_and_levels_come_from_activity(self):
        self.assertEqual(progress.overview(self.uid)["stats"]["xp"], 0)
        repo.log_activity(self.uid, "question", None, {})
        self.assertEqual(progress.compute_stats(self.uid)["xp"], 10)
        info = progress.level_info(0)
        self.assertEqual((info["level"], info["progress"]), (1, 0))
        self.assertEqual(progress.level_info(60)["level"], 2)
        self.assertGreater(progress.level_info(500)["level"], 2)

    def test_streak_achievements_and_new_unlock_reported_once(self):
        nb = repo.create_notebook(self.uid, "N")["id"]
        now = datetime.now(timezone.utc)
        for d in (0, 1, 2):
            db.run("INSERT INTO activity(user_id,kind,notebook_id,meta,created_at) VALUES(?,?,?,?,?)",
                   (self.uid, "question", nb, "{}", (now - timedelta(days=d)).isoformat(timespec="seconds")))
        first = progress.evaluate(self.uid)
        self.assertIn("streak_3", {a["key"] for a in first})
        self.assertEqual(progress.evaluate(self.uid), [])  # never announced twice
        self.assertEqual(progress.compute_stats(self.uid)["current_streak"], 3)

    def test_five_hours_achievement(self):
        nb = repo.create_notebook(self.uid, "N")["id"]
        db.run("INSERT INTO study_sessions(user_id,notebook_id,section,local_date,started_at,last_active_at,seconds) VALUES(?,?,?,?,?,?,?)",
               (self.uid, nb, "ask", "2026-11-01", db.now(), db.now(), 5 * 3600))
        self.assertIn("study_5h", {a["key"] for a in progress.evaluate(self.uid)})

    def test_users_are_isolated(self):
        other = make_user("o@x.com")
        nb = repo.create_notebook(self.uid, "Mine")["id"]
        repo.log_activity(self.uid, "question", nb, {})
        self.assertEqual(progress.compute_stats(other)["questions_asked"], 0)
        self.assertEqual(progress.overview(other)["stats"]["by_notebook"], [])

    def test_short_sessions_are_not_counted_as_sessions(self):
        nb = repo.create_notebook(self.uid, "N")["id"]
        study.heartbeat(self.uid, nb, "ask", 0, now=at(0))
        study.heartbeat(self.uid, nb, "ask", 0, now=at(15))  # 15 s: below the 30 s minimum
        self.assertEqual(progress.compute_stats(self.uid)["sessions"], 0)


class TestBM25(unittest.TestCase):
    def test_ranks_by_relevance(self):
        idx = bm25.BM25Index([1, 2, 3], ["the mitochondria produce energy for the cell",
                                         "photosynthesis happens in chloroplasts",
                                         "newton described force and motion"])
        self.assertEqual(idx.search("where is energy produced in the cell", 3)[0][0], 1)
        self.assertEqual(idx.search("xylophone", 3), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
