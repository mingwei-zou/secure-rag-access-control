"""The expected IDs are written by hand, independently of the policy query."""
import json
import unittest
from unittest.mock import patch

import lab


QUERY = "orion outage update"
# actor, UTC time, top-k, expected citations in descending relevance
CASES = [
    ("alex", "08:59:59", 2, ["GEN-01"]),
    ("alex", "09:00:00", 2, ["SEC-07", "GEN-01"]),
    ("alex", "09:59:59", 2, ["SEC-07", "GEN-01"]),
    ("alex", "10:00:00", 2, ["GEN-01"]),
    ("alex", "10:00:01", 2, ["GEN-01"]),
    ("alex", "10:00:01", 1, ["GEN-01"]),
    ("alex", "09:15:00", 1, ["SEC-07"]),
    ("jo", "08:00:00", 2, ["SEC-07", "GEN-01"]),
    ("jo", "11:00:00", 2, ["SEC-07", "GEN-01"]),
    ("pat", "09:00:00", 2, ["LAW-03", "GEN-01"]),
    ("lee", "09:00:00", 2, []),
    ("unknown", "09:00:00", 2, []),
]


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.db = lab.database()
        self.addCleanup(self.db.close)

    def test_citation_matrix(self):
        for user, clock, k, expected in CASES:
            with self.subTest(user=user, clock=clock, k=k):
                result = lab.search(self.db, user, lab.utc(clock), QUERY, k)
                self.assertEqual([r["citation"] for r in result["results"]], expected)

    def test_ranker_input_is_already_scoped(self):
        with patch.object(lab, "rank", wraps=lab.rank) as spy:
            lab.search(self.db, "alex", lab.utc("10:00:00"), QUERY, 1)
            ids = {r["doc_id"] for r in spy.call_args.args[0]}
            self.assertEqual(ids, {"GEN-01", "GEN-02"})

    def test_expired_content_absent_from_payload(self):
        response = lab.search(self.db, "alex", lab.utc("10:00:00"), QUERY)
        body = json.dumps(response)
        self.assertIn("Orion service bulletin", body)
        for fragment in ("SEC-07", "LAW-03", "Orion outage", "draft notice", "configuration change"):
            self.assertNotIn(fragment, body)

    def test_early_revocation_on_next_request(self):
        at = lab.utc("09:30:00")
        before = lab.search(self.db, "alex", at, QUERY)
        self.db.execute("DELETE FROM grants WHERE user_id = 'alex'")
        after = lab.search(self.db, "alex", at, QUERY)
        self.assertEqual(len(before["results"]), 2)
        self.assertEqual([hit["citation"] for hit in after["results"]], ["GEN-01"])

    def test_no_match_and_no_raw_query_in_audit(self):
        secret = "unmatched-private-phrase"
        self.assertEqual(lab.search(self.db, "alex", lab.utc("09:30:00"), secret)["results"], [])
        lab.search(self.db, "alex", lab.utc("09:30:00"), QUERY)
        sql = (lab.ROOT / "audit.sql").read_text(encoding="utf-8")
        audit = [dict(r) for r in self.db.execute(sql)]
        self.assertEqual([r["basis"] for r in audit], [None, "temporary", "role:staff"])
        self.assertEqual([r["result_count"] for r in audit], [0, 2, 2])
        raw = [tuple(r) for t in ("audit", "audit_hits") for r in self.db.execute(f"SELECT * FROM {t}")]
        for fragment in (secret, QUERY, "Orion service bulletin", "configuration change"):
            self.assertNotIn(fragment, str(raw))

    def test_invalid_limit(self):
        for k in (0, -1, 21, True, 1.5):
            with self.assertRaises(ValueError):
                lab.search(self.db, "alex", lab.utc("09:30:00"), QUERY, k)


if __name__ == "__main__":
    unittest.main()
