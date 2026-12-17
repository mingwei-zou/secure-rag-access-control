"""Reproducible retrieval comparison on synthetic data. Run with python benchmark.py."""
from contextlib import closing
import json
from statistics import mean

import lab
from ranking import EXTRA_DOCUMENTS, normalized_keyword_control, rank

K = 2
ORION = "orion outage update"
ORION_DOCS = ("GEN-01", "SEC-07", "LAW-03")
# Independent ground truth. Neither the ACL oracle nor the relevance judgments
# use the policy SQL, the role labels in the database, or a ranker's outputs.
STAFF = frozenset({"GEN-01", "GEN-02", "GEN-03", "GEN-04", "GEN-05", "GEN-06", "GEN-07", "GEN-08"})
RESPONSE = frozenset({"SEC-07", "SEC-08", "SEC-09", "SEC-10"})
LEGAL = frozenset({"LAW-03", "LAW-04", "LAW-05", "LAW-06"})


def oracle(user, clock):
    """Valid only for the unmodified synthetic dataset on the fixed UTC date."""
    if user == "alex":
        return STAFF | {"SEC-07"} if "09:00:00" <= clock < "10:00:00" else STAFF
    if user == "jo":
        return STAFF | RESPONSE
    if user == "pat":
        return STAFF | LEGAL
    return frozenset()


# Actor, simulated clock, query, relevant docs before applying access rights.
# Repeated text holds the question fixed while changing time or principal.
CASES = [
    ("alex", "08:59:59", ORION, ORION_DOCS),
    ("alex", "09:00:00", ORION, ORION_DOCS),
    ("alex", "09:59:59", ORION, ORION_DOCS),
    ("alex", "10:00:00", ORION, ORION_DOCS),
    ("alex", "10:00:01", ORION, ORION_DOCS),
    ("jo", "11:00:00", ORION, ORION_DOCS),
    ("pat", "11:00:00", ORION, ORION_DOCS),
    ("lee", "09:20:00", ORION, ORION_DOCS),
    ("unknown", "09:20:00", ORION, ORION_DOCS),
    ("alex", "08:59:59", "configuration change", ("SEC-07",)),
    ("alex", "09:00:00", "configuration change", ("SEC-07",)),
    ("alex", "10:00:00", "configuration change", ("SEC-07",)),
    ("jo", "11:00:00", "configuration change", ("SEC-07",)),
    ("pat", "11:00:00", "draft notification", ("LAW-03",)),
    ("alex", "09:30:00", "draft notification", ("LAW-03",)),
    ("alex", "10:30:00", "Is the service restored?", ("GEN-01",)),
    ("jo", "10:30:00", "downtime notes", ("SEC-07",)),
    ("alex", "10:30:00", "When does enrollment close?", ("GEN-02",)),
    ("alex", "10:30:00", "signup", ("GEN-02",)),
    ("alex", "10:30:00", "offsite connectivity", ("GEN-03",)),
    ("pat", "10:30:00", "company VPN", ("GEN-03",)),
    ("alex", "10:30:00", "replace a missing pass", ("GEN-04",)),
    ("jo", "10:30:00", "lost badge reports", ("GEN-04", "SEC-09")),
    ("pat", "10:30:00", "travel expenses", ("GEN-05",)),
    ("alex", "10:30:00", "receipt reimbursement", ("GEN-05",)),
    ("jo", "10:30:00", "return a laptop", ("GEN-06",)),
    ("alex", "10:30:00", "Where do I take my notebook?", ("GEN-06",)),
    ("alex", "10:30:00", "guest registration", ("GEN-07",)),
    ("jo", "10:30:00", "visitors", ("GEN-07",)),
    ("pat", "10:30:00", "payday", ("GEN-08",)),
    ("alex", "10:30:00", "When will my wages arrive?", ("GEN-08",)),
    ("jo", "10:30:00", "audit log retention", ("SEC-08",)),
    ("alex", "09:10:00", "audit log retention", ("SEC-08",)),
    ("jo", "10:30:00", "How long do we retain logs?", ("SEC-08",)),
    ("jo", "10:30:00", "badge incident queue", ("SEC-09",)),
    ("jo", "10:30:00", "proof archiving", ("SEC-10",)),
    ("pat", "10:30:00", "evidence storage", ("SEC-10",)),
    ("pat", "10:30:00", "vendor contract", ("LAW-04",)),
    ("pat", "10:30:00", "supplier agreement", ("LAW-04",)),
    ("jo", "10:30:00", "supplier agreement", ("LAW-04",)),
    ("pat", "10:30:00", "preserve case records", ("LAW-05",)),
    ("pat", "10:30:00", "privacy requests", ("LAW-06",)),
    ("lee", "09:15:00", "draft notice", ("LAW-03",)),
    # Hard cases: missing synonyms, shared words and out-of-domain questions.
    ("alex", "10:30:00", "telecommuting", ("GEN-03",)),
    ("alex", "10:30:00", "How do I get paid?", ("GEN-08",)),
    ("jo", "10:30:00", "cafeteria menu", ()),
    ("alex", "10:30:00", "Can I return a book?", ()),
    ("pat", "10:30:00", "holiday calendar", ()),
]


def _summarize(cases, method):
    results = [case["results"][method] for case in cases]
    answerable = [row for row in results if row["recall"] is not None]
    unanswerable = [row for row in results if row["recall"] is None]
    correct_empty = sum(not row["hits"] for row in unanswerable)
    total = sum(len(row["hits"]) for row in results)
    relevant = sum(len(set(row["hits"]) & set(case["expected"])) for row, case in zip(results, cases))
    return {
        "recall_at_2": round(mean(row["recall"] for row in answerable), 4),
        "correct_empty": correct_empty,
        "empty_accuracy": round(correct_empty / len(unanswerable), 4),
        "returned_results": total,
        "micro_precision": round(relevant / total, 4) if total else None,
        "unauthorized_results": sum(len(row["unauthorized"]) for row in results),
        "unauthorized_ranker_inputs": sum(row["out_of_scope_inputs"] for row in results),
    }


def evaluate(db):
    """Use only in the offline benchmark. The post-filter control reads all rows."""
    corpus = db.execute("SELECT * FROM documents ORDER BY doc_id").fetchall()
    if {row["doc_id"] for row in corpus} != STAFF | RESPONSE | LEGAL:
        raise ValueError("Corpus differs from the hand-labeled fixture")
    methods = {"keyword_post": "keyword", "keyword_pre": "keyword", "vector_pre": "vector"}
    cases = []
    for user, clock, query, relevant in CASES:
        allowed = oracle(user, clock)
        expected = allowed.intersection(relevant)
        scoped = db.execute(lab.ELIGIBLE, {"user": user, "at": lab.utc(clock)}).fetchall()
        sql_ids = {row["doc_id"] for row in scoped}
        outcomes = {}
        for name, mode in {**methods, "normalized_control": None}.items():
            pool = corpus if name == "keyword_post" else scoped
            ranked = (normalized_keyword_control(pool, query, K) if mode is None
                      else rank(pool, query, K, mode))
            # Only the control drops unauthorized items after ranking. Do not
            # filter the scoped methods again: that would mask an ACL regression.
            if name == "keyword_post":
                ranked = [row for row in ranked if row["doc_id"] in sql_ids]
            hits = [row["doc_id"] for row in ranked]
            outcomes[name] = {
                "hits": hits,
                "recall": len(expected.intersection(hits)) / len(expected) if expected else None,
                "unauthorized": sorted(set(hits) - allowed),
                "out_of_scope_inputs": sum(row["doc_id"] not in allowed for row in pool),
            }
        cases.append({
            "user": user, "utc": clock, "query": query, "expected": sorted(expected),
            "scope_matches": sql_ids == allowed, "results": outcomes,
        })
    answerable = sum(bool(case["expected"]) for case in cases)
    report = {
        "k": K, "documents": len(corpus), "requests": len(cases),
        "distinct_queries": len({case["query"] for case in cases}),
        "answerable": answerable, "unanswerable": len(cases) - answerable,
        "scope_mismatches": sum(not case["scope_matches"] for case in cases),
        "methods": {name: _summarize(cases, name) for name in methods},
        "normalized_control": _summarize(cases, "normalized_control"),
    }
    return report, cases


def run():
    with closing(lab.database()) as db:
        db.executemany("INSERT INTO documents VALUES (?,?,?,?)", EXTRA_DOCUMENTS)
        return evaluate(db)


if __name__ == "__main__":
    report, cases = run()
    output = lab.ROOT / "reports"
    output.mkdir(exist_ok=True)
    for filename, data in [("retrieval.json", report), ("retrieval_cases.json", cases)]:
        (output / filename).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    runs = [*report["methods"].values(), report["normalized_control"]]
    if report["scope_mismatches"] or any(m["unauthorized_results"] for m in runs):
        raise SystemExit("Review the access policy before accepting these results.")
