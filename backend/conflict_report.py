"""JSON snapshots produced by conflict-resolution Agents."""
import json


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_conflict_triage (
 session_id TEXT PRIMARY KEY, report TEXT NOT NULL
);
"""


def write(conn, session_id, report):
    conn.execute(
        "INSERT OR REPLACE INTO wb_conflict_triage VALUES(?,?)",
        (session_id, json.dumps(report, ensure_ascii=False)),
    )


def save(conn, session_id, report):
    write(conn, session_id, report)
    conn.commit()


def load(conn, session_id, _repo=""):
    row = conn.execute(
        "SELECT report FROM wb_conflict_triage WHERE session_id=?",
        (session_id,),
    ).fetchone()
    if not row:
        return None
    report = json.loads(row[0])
    return report if isinstance(report, dict) else None
