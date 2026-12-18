"""Delete throwaway accounts created by the automated HTTP/E2E suites.

Matches only the suite-specific email patterns (alpha_/beta_/rl_/conc_/e2e_*/user2_*
with a run-id suffix). Deliberately does NOT touch:
  - the real owner account,
  - early ambiguous accounts such as test@example.com, e2e@test.com, user2@test.com
    (no run-id underscore, so they fall outside these patterns).
Deletes cascade to each user's notebooks/chats/quizzes via FK.
Exit 0 = cleaned, 1 = error (rolled back).
"""
import sqlite3
import sys

DB = r"D:\study gen ai\Study-Gen-AI\backend\data\studygen.db"
PATTERNS = [
    "alpha_*@test.com",
    "beta_*@test.com",
    "rl_*@test.com",
    "conc_*@*.test",
    "e2e_*@test.com",
    "user2_*@test.com",
]


def main() -> int:
    con = sqlite3.connect(DB)
    con.execute("PRAGMA busy_timeout=5000")
    cur = con.cursor()
    where = " or ".join("email glob ?" for _ in PATTERNS)
    rows = cur.execute(f"select id,email from users where {where} order by id", PATTERNS).fetchall()
    if not rows:
        print("[cleanup] no throwaway test accounts found")
        con.close()
        return 0
    notebooks = sum(
        cur.execute("select count(*) from notebooks where user_id=?", (r[0],)).fetchone()[0]
        for r in rows
    )
    try:
        cur.executemany("delete from users where id=?", [(r[0],) for r in rows])
        con.commit()
    except Exception as exc:  # noqa: BLE001
        con.rollback()
        print(f"[cleanup] ERROR rolled back: {exc}", file=sys.stderr)
        con.close()
        return 1
    print(f"[cleanup] removed {len(rows)} throwaway account(s), {notebooks} notebook(s) via cascade")
    remaining = cur.execute("select count(*) from users").fetchone()[0]
    print(f"[cleanup] {remaining} user(s) remain")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())