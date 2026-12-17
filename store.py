"""SQLite state for a single-process, synthetic SecureRAG instance."""
import json
import sqlite3
from contextlib import contextmanager
from threading import RLock

from lab import ELIGIBLE, ROOT
from ranking import EXTRA_DOCUMENTS


class Store:
    def __init__(self, path, now):
        self.lock = RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if not self.db.execute("PRAGMA user_version").fetchone()[0]:
            self._initialize(now)
        elif self.db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unsupported lab database version")

    def _initialize(self, now):
        # The CLI uses a fixed date. The server starts with a fresh one-hour grant.
        with self.db as db:
            db.executescript("BEGIN IMMEDIATE;\n" + (ROOT / "fixtures.sql").read_text("utf-8") + """
                DELETE FROM grants;
                INSERT INTO users VALUES ('robin', 1);
                INSERT INTO memberships VALUES ('robin','admin'),('jo','analyst');
                CREATE TABLE events (
                    event_id INTEGER PRIMARY KEY,
                    ts INTEGER NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    request_id INTEGER REFERENCES audit(request_id),
                    details TEXT NOT NULL
                );
                CREATE INDEX recent_events ON events(ts, action, outcome);
                PRAGMA user_version=1;
            """)
            db.executemany("INSERT INTO documents VALUES (?,?,?,?)", EXTRA_DOCUMENTS)
            db.execute("INSERT INTO grants VALUES ('alex','SEC-07',?,?)", (now, now + 3600))
            event(db, now, "fixture", "grant", user_id="alex", doc_id="SEC-07", ttl_seconds=3600)

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self.db


def roles(db, user):
    return [row[0] for row in db.execute("""
        SELECT m.role FROM memberships m JOIN users u USING(user_id)
        WHERE u.enabled AND u.user_id=? ORDER BY m.role
    """, (user,))]


def eligible(db, user, now):
    return [dict(r) for r in db.execute(ELIGIBLE, {"user": user, "at": now})]


def change_grant(db, actor, user, doc, ttl, now):
    # A lab admin can manage a single current window for a staff member.
    if "staff" not in roles(db, user) or not db.execute(
        "SELECT 1 FROM documents WHERE doc_id=?", (doc,)
    ).fetchone():
        return False
    db.execute("DELETE FROM grants WHERE user_id=? AND doc_id=?", (user, doc))
    if ttl:
        db.execute("INSERT INTO grants VALUES (?,?,?,?)", (user, doc, now, now + ttl))
    event(db, now, actor, "grant" if ttl else "revoke", user_id=user, doc_id=doc, ttl_seconds=ttl)
    return True


def event(db, ts, actor, action, outcome="success", request_id=None, **details):
    db.execute(
        "INSERT INTO events(ts,actor,action,outcome,request_id,details) VALUES(?,?,?,?,?,?)",
        (ts, actor, action, outcome, request_id, json.dumps(details, separators=(",", ":"))),
    )


def record_search(db, ts, user, mode, hits, answers):
    request_id = db.execute(
        "INSERT INTO audit(user_id,at_utc,policy,result_count) VALUES(?,?,?,?)",
        (user, ts, "roles-and-grants-v1", len(hits)),
    ).lastrowid
    evidence = [{"doc_id": h["doc_id"], "basis": h["basis"]} for h in hits]
    db.executemany("INSERT INTO audit_hits VALUES(?,?,?,?)", [
        (request_id, i, hit["doc_id"], hit["basis"]) for i, hit in enumerate(hits, 1)
    ])
    event(db, ts, user, "search", "success" if hits else "empty", request_id,
          mode=mode, count=len(hits), hits=evidence, citations=[a["citation"] for a in answers])
    ends = [db.execute("""
        SELECT MAX(ends) FROM grants WHERE user_id=? AND doc_id=? AND starts<=? AND ends>?
    """, (user, h["doc_id"], ts, ts)).fetchone()[0] for h in hits if h["basis"] == "temporary"]
    return request_id, min(ends, default=None)


def events(db, limit):
    rows = db.execute("SELECT * FROM events ORDER BY event_id DESC LIMIT ?", (limit,))
    return [dict(dict(row), details=json.loads(row["details"])) for row in rows]


def alerts(db, now):
    rows = db.execute("""
        SELECT actor, action, COUNT(*) AS total FROM events
        WHERE ts BETWEEN ? AND ? AND action IN ('login','forbidden') AND outcome='denied'
        GROUP BY actor, action HAVING COUNT(*) >= 3 ORDER BY total DESC, actor, action
    """, (now - 300, now))
    names = {"login": "Failed sign-ins · 5 min", "forbidden": "Forbidden actions · 5 min"}
    return [{"actor": r["actor"], "rule": names[r["action"]], "count": r["total"]} for r in rows]
