"""Offline, synthetic retrieval lab. The actor and clock are trusted test inputs."""
from datetime import datetime
from pathlib import Path
import re
import sqlite3

ROOT = Path(__file__).resolve().parent
ELIGIBLE = (ROOT / "eligible.sql").read_text(encoding="utf-8")
POLICY = "roles-and-grants-v1"


def database():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript((ROOT / "fixtures.sql").read_text(encoding="utf-8"))
    return db


def utc(clock):
    """A fixed lab day keeps boundary tests reproducible."""
    return int(datetime.fromisoformat(f"2027-01-15T{clock}+00:00").timestamp())


def tokens(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def rank(candidates, query, k):
    terms = tokens(query)
    scored = []
    for row in candidates:
        score = len(terms & tokens(row["title"] + " " + row["body"]))
        if score:
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["doc_id"]))
    return [row for _, row in scored[:k]]


def search(db, user, at, query, k=2):
    """No result cache. The same request is reauthorized on every call."""
    if type(k) is not int or not 1 <= k <= 20:
        raise ValueError("k must be an integer from 1 to 20")
    if type(at) is not int:
        raise ValueError("at must be integer UTC seconds")
    with db:
        candidates = db.execute(ELIGIBLE, {"user": user, "at": at}).fetchall()
        hits = rank(candidates, query, k)
        request = db.execute(
            "INSERT INTO audit(user_id, at_utc, policy, result_count) VALUES (?,?,?,?)",
            (user, at, POLICY, len(hits)),
        ).lastrowid
        db.executemany(
            "INSERT INTO audit_hits VALUES (?,?,?,?)",
            [(request, i, row["doc_id"], row["basis"]) for i, row in enumerate(hits, 1)],
        )
    # Project only returned documents. Policy reasons stay in the analyst view.
    return {
        "request_id": request,
        "results": [
            {"citation": row["doc_id"], "title": row["title"], "excerpt": row["body"][:100]}
            for row in hits
        ],
    }
