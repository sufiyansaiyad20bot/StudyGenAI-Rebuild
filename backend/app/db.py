import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

log = logging.getLogger("studygen.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  level TEXT NOT NULL DEFAULT 'beginner',
  robot_mode TEXT NOT NULL DEFAULT 'full',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notebooks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  color INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  notebook_id INTEGER NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  filename TEXT NOT NULL,
  ext TEXT NOT NULL,
  stored_name TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'processing',
  error TEXT,
  page_count INTEGER NOT NULL DEFAULT 0,
  chunk_count INTEGER NOT NULL DEFAULT 0,
  char_count INTEGER NOT NULL DEFAULT 0,
  embed_model TEXT,
  created_at TEXT NOT NULL,
  processed_at TEXT,
  needs_reindex INTEGER NOT NULL DEFAULT 0,
  UNIQUE(notebook_id, sha256)
);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  notebook_id INTEGER NOT NULL,
  idx INTEGER NOT NULL,
  page INTEGER,
  text TEXT NOT NULL,
  embedding BLOB NOT NULL,
  dim INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_id, idx);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  notebook_id INTEGER NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  meta TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_nb ON messages(notebook_id, id);
CREATE TABLE IF NOT EXISTS quizzes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  notebook_id INTEGER NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  source_ids TEXT NOT NULL,
  questions TEXT NOT NULL,
  answers TEXT,
  score INTEGER,
  created_at TEXT NOT NULL,
  submitted_at TEXT
);
CREATE TABLE IF NOT EXISTS revision_notes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INTEGER NOT NULL UNIQUE REFERENCES sources(id) ON DELETE CASCADE,
  notebook_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'generating',
  error TEXT,
  content TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  notebook_id INTEGER,
  meta TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_user ON activity(user_id, created_at);
CREATE TABLE IF NOT EXISTS study_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  notebook_id INTEGER REFERENCES notebooks(id) ON DELETE SET NULL,
  section TEXT,
  local_date TEXT NOT NULL,
  started_at TEXT NOT NULL,
  last_active_at TEXT NOT NULL,
  seconds INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON study_sessions(user_id, local_date);
CREATE TABLE IF NOT EXISTS achievements(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  key TEXT NOT NULL,
  unlocked_at TEXT NOT NULL,
  PRIMARY KEY(user_id, key)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    c = sqlite3.connect(str(settings.db_path), timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()]
        if "robot_mode" not in cols:  # database created by an earlier version
            c.execute("ALTER TABLE users ADD COLUMN robot_mode TEXT NOT NULL DEFAULT 'full'")
        src_cols = [r["name"] for r in c.execute("PRAGMA table_info(sources)").fetchall()]
        if "needs_reindex" not in src_cols:
            c.execute("ALTER TABLE sources ADD COLUMN needs_reindex INTEGER NOT NULL DEFAULT 0")
        # Anything left "processing" by a crash/restart can never finish: mark it failed.
        c.execute(
            "UPDATE sources SET status='failed', error=? WHERE status='processing'",
            ("Processing was interrupted by a restart. Press Retry.",),
        )
        c.execute(
            "UPDATE revision_notes SET status='failed', error=? WHERE status='generating'",
            ("Generation was interrupted by a restart. Press Regenerate.",),
        )
    log.info("db ready path=%s", settings.db_path)


def one(sql, params=()):
    with conn() as c:
        return c.execute(sql, params).fetchone()


def all_(sql, params=()):
    with conn() as c:
        return c.execute(sql, params).fetchall()


def run(sql, params=()):
    """Execute a write; returns lastrowid."""
    with conn() as c:
        return c.execute(sql, params).lastrowid


def jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def jload(s, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default
