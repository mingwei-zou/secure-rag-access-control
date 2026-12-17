"""Check both rankers, policy invariants and independent evaluation labels."""
import json
import unittest

import benchmark
import lab
from ranking import EXTRA_DOCUMENTS, rank


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.db = lab.database()
        self.addCleanup(self.db.close)
        self.db.executemany("INSERT INTO documents VALUES (?,?,?,?)", EXTRA_DOCUMENTS)

    def scoped(self, user="alex", clock="10:00:00"):
        return self.db.execute(lab.ELIGIBLE, {"user": user, "at": lab.utc(clock)}).fetchall()

    def test_top_two_survive_grant_boundaries(self):
        expected = [
            ("08:59:59", ["GEN-01"]),
            ("09:00:00", ["SEC-07", "GEN-01"]),
            ("09:59:59", ["SEC-07", "GEN-01"]),
            ("10:00:00", ["GEN-01"]),
        ]
        for mode in ("keyword", "vector"):
            for clock, ids in expected:
                with self.subTest(mode=mode, clock=clock):
                    rows = rank(self.scoped(clock=clock), benchmark.ORION, mode=mode)
                    self.assertEqual([r["doc_id"] for r in rows], ids)

    def test_role_and_account_changes_on_next_request(self):
        def search():
            return [r["doc_id"] for r in rank(self.scoped("jo"), benchmark.ORION)]

        self.assertEqual(search(), ["SEC-07", "GEN-01"])
        self.db.execute("DELETE FROM memberships WHERE user_id='jo' AND role='responder'")
        self.assertEqual(search(), ["GEN-01"])
        self.db.execute("UPDATE users SET enabled=0 WHERE user_id='jo'")
        self.assertEqual(search(), [])

    def test_paraphrase_requires_normalization(self):
        rows = self.scoped()
        self.assertFalse(rank(rows, "offsite connectivity", mode="keyword"))
        hits = rank(rows, "offsite connectivity")
        self.assertEqual([r["doc_id"] for r in hits], ["GEN-03"])
        self.assertIs(hits[0], next(r for r in rows if r["doc_id"] == "GEN-03"))

    def test_empty_unknown_and_stop_words(self):
        for mode in ("keyword", "vector"):
            self.assertEqual(rank([], benchmark.ORION, mode=mode), [])
            for query in ("", "???", "the a my with", "unknownphrase"):
                self.assertEqual(rank(self.scoped(), query, mode=mode), [])

    def test_threshold_rejects_a_weak_partial_hit(self):
        row = {"title": "Inventory", "body": " ".join(str(n) for n in range(100)), "doc_id": "A"}
        self.assertEqual(rank([row], "99", mode="keyword"), [row])
        self.assertEqual(rank([row], "99"), [])

    def test_ties_and_limits(self):
        candidates = [{"title": "example", "body": "", "doc_id": key} for key in ["C", "A", "B"]]
        for mode in ("keyword", "vector"):
            hits = rank(iter(candidates), "example", k=2, mode=mode)
            self.assertEqual([r["doc_id"] for r in hits], ["A", "B"])
            for k in (0, -1, 21, True, "2", 2.5):
                with self.assertRaises(ValueError):
                    rank(candidates, "example", k=k, mode=mode)
        with self.assertRaises(ValueError):
            rank(candidates, "example", mode="unknown")

    def test_oracle_detects_access_drift(self):
        # A stray membership would change actual access, while our hand-coded
        # labels still expect Alex to have no legal access.
        self.db.execute("INSERT INTO memberships VALUES ('alex', 'counsel')")
        report, _ = benchmark.evaluate(self.db)
        self.assertGreater(report["scope_mismatches"], 0)
        self.assertGreater(report["methods"]["vector_pre"]["unauthorized_results"], 0)

    def test_benchmark_snapshot_and_safety(self):
        report, cases = benchmark.run()
        self.assertEqual(report["scope_mismatches"], 0)
        self.assertGreater(report["distinct_queries"], 20)
        self.assertEqual(len(cases), report["answerable"] + report["unanswerable"])
        for name, data in report["methods"].items():
            self.assertEqual(data["unauthorized_results"], 0)
            if name.endswith("_pre"):
                self.assertEqual(data["unauthorized_ranker_inputs"], 0)
        self.assertEqual(report["normalized_control"]["unauthorized_results"], 0)
        self.assertEqual(report["normalized_control"]["unauthorized_ranker_inputs"], 0)
        methods = report["methods"]
        self.assertGreater(methods["keyword_post"]["unauthorized_ranker_inputs"], 0)
        self.assertLess(methods["keyword_post"]["recall_at_2"], methods["keyword_pre"]["recall_at_2"])
        for name, current in [("retrieval.json", report), ("retrieval_cases.json", cases)]:
            saved = (lab.ROOT / "reports" / name).read_text(encoding="utf-8")
            self.assertEqual(json.loads(saved), current)


if __name__ == "__main__":
    unittest.main()
