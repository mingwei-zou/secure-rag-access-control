"""End-to-end policy checks with an in-process ASGI client and a controllable UTC clock."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import answering
from identity import credentials
from server import create_app


NOW = 1_800_000_000
ORION = "orion outage update"


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.passwords = credentials()
        self.app = self.make_app()
        self.client = self.enterContext(TestClient(self.app))

    def make_app(self, path=":memory:"):
        return create_app(self.passwords, path=path, clock=lambda: self.now)

    def login(self, user, client=None):
        response = (client or self.client).post(
            "/api/login", json={"username": user, "password": self.passwords[user]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], user)
        self.assertEqual(response.json()["expires_at"], self.now + 1800)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def search(self, headers, query=ORION, **extra):
        return self.client.post("/api/search", headers=headers, json={"query": query, **extra})

    def grant(self, headers, seconds, user="alex", doc="SEC-07", status=204):
        result = self.client.post("/api/grants", headers=headers, json={
            "user_id": user, "doc_id": doc, "ttl_seconds": seconds,
        })
        self.assertEqual(result.status_code, status)

    def audit(self, analyst):
        result = self.client.get("/api/audit", headers=analyst)
        self.assertEqual(result.status_code, 200)
        return result.json()

    def assert_sources(self, response, expected, until=None):
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        for key in ("answers", "results"):
            self.assertEqual([item["citation"] for item in payload[key]], expected)
        self.assertEqual(payload["valid_until"], until)
        self.assertNotIn("basis", response.text)

    def test_credentials_required_and_inactive_actor_rejected(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        for user in ("lee", "unknown", "alex"):
            denied = self.client.post("/api/login", json={
                "username": user, "password": self.passwords["lee"]
            })
            self.assertEqual(denied.status_code, 401)
            self.assertEqual(denied.json(), {"detail": "Invalid credentials."})
        for route in ("/api/grants", "/api/audit", "/api/audit/export"):
            self.assertEqual(self.client.get(route).status_code, 401)
        for header in ("", "Bearer invalid", "Bearer " + "x" * 2050):
            self.assertEqual(self.search({"Authorization": header}).status_code, 401)

    def test_account_changes_take_effect_with_an_existing_session(self):
        jo = self.login("jo")
        self.assert_sources(self.search(jo), ["SEC-07", "GEN-01"])
        with self.app.state.store.transaction() as db:
            db.execute("DELETE FROM memberships WHERE user_id='jo' AND role='responder'")
        self.assert_sources(self.search(jo), ["GEN-01"])
        with self.app.state.store.transaction() as db:
            db.execute("UPDATE users SET enabled=0 WHERE user_id='jo'")
        self.assertEqual(self.search(jo).status_code, 401)
        self.assertEqual(self.client.get("/api/audit", headers=jo).status_code, 401)

    def test_roles_separate_search_audit_and_grant_management(self):
        alex, jo, pat, robin = map(self.login, ("alex", "jo", "pat", "robin"))
        for mode in ("keyword", "vector"):
            self.assert_sources(self.search(pat, mode=mode), ["LAW-03", "GEN-01"])
            self.assert_sources(self.search(jo, mode=mode), ["SEC-07", "GEN-01"])
        for actor in (alex, jo, pat):
            self.grant(actor, 60, doc="LAW-03", status=403)
            self.assertEqual(self.client.get("/api/grants", headers=actor).status_code, 403)
        for actor in (alex, pat, robin):
            for route in ("/api/audit", "/api/audit/export"):
                self.assertEqual(self.client.get(route, headers=actor).status_code, 403)
        self.assertEqual(self.search(robin).status_code, 403)
        self.assert_sources(self.search(alex), ["SEC-07", "GEN-01"], NOW + 3600)
        catalog = self.client.get("/api/grants", headers=robin).json()
        self.assertCountEqual(catalog["users"], ["alex", "jo", "pat"])
        self.assertTrue(all(set(doc) == {"doc_id", "title"} for doc in catalog["documents"]))

    def test_termination_is_per_session_and_expiry_is_exclusive(self):
        first, second = self.login("alex"), self.login("alex")
        self.assertEqual(self.client.post("/api/logout", headers=first).status_code, 204)
        self.assertEqual(self.search(first).status_code, 401)
        self.now += 1799
        self.assertEqual(self.search(second).status_code, 200)
        self.now += 1
        self.assertEqual(self.search(second).status_code, 401)
        self.assertEqual(self.client.post("/api/logout", headers=second).status_code, 401)

    def test_revoke_replace_and_expire_grants_without_affecting_roles(self):
        robin, alex, jo = self.login("robin"), self.login("alex"), self.login("jo")
        self.grant(robin, 0)
        self.assert_sources(self.search(alex), ["GEN-01"])
        self.grant(robin, 120)
        self.grant(robin, 10)
        self.now += 9
        self.assert_sources(self.search(alex), ["SEC-07", "GEN-01"], NOW + 10)
        self.now += 1
        self.assert_sources(self.search(alex), ["GEN-01"])
        self.assertEqual(self.client.get("/api/grants", headers=robin).json()["grants"], [])
        self.grant(robin, 120, user="jo")
        self.assert_sources(self.search(jo), ["SEC-07", "GEN-01"])
        self.grant(robin, 0, user="jo")
        self.assert_sources(self.search(jo), ["SEC-07", "GEN-01"])

    def test_earliest_visible_grant_sets_response_lifetime(self):
        robin, alex = self.login("robin"), self.login("alex")
        self.grant(robin, 30, doc="LAW-03")
        self.assert_sources(self.search(alex, k=3, mode="keyword"),
                            ["LAW-03", "SEC-07", "GEN-01"], NOW + 30)
        self.now += 30
        self.assert_sources(self.search(alex), ["SEC-07", "GEN-01"], NOW + 3600)

    def test_request_validation_rejects_client_policy_fields_and_redacts_errors(self):
        alex, robin = self.login("alex"), self.login("robin")
        secret = "private-form-marker"
        for fields in ({"k": True}, {"k": 21}, {"k": 0}, {"mode": "bad"}, {"user_id": "jo"},
                       {"at": NOW}, {"query": "   "}, {"query": secret * 20}):
            result = self.search(alex, **{"query": secret, **fields})
            self.assertEqual(result.status_code, 422)
            self.assertNotIn(secret, result.text)
        bad_login = self.client.post("/api/login", json={"username": "X", "password": secret})
        self.assertEqual(bad_login.status_code, 422)
        self.assertNotIn(secret, bad_login.text)
        for ttl in (True, "15", -1, 1, 9, 3601):
            self.grant(robin, ttl, status=422)
        for user in ("lee", "robin", "absent"):
            self.grant(robin, 60, user=user, status=422)
        self.grant(robin, 60, doc="SEC-99", status=422)
        self.assert_sources(self.search(alex), ["SEC-07", "GEN-01"], NOW + 3600)

    def test_grant_revoked_by_another_request_while_selector_is_running(self):
        alex, robin, jo = self.login("alex"), self.login("robin"), self.login("jo")
        started, resume = Event(), Event()

        def paused_selector(query, hits, model):
            self.assertEqual([h["doc_id"] for h in hits], ["SEC-07", "GEN-01"])
            started.set()
            self.assertTrue(resume.wait(5), "Grant operation blocked by inference")
            return ["SEC-07"]

        with patch.object(answering, "choose", paused_selector), ThreadPoolExecutor(1) as worker:
            future = worker.submit(self.search, alex)
            try:
                self.assertTrue(started.wait(5))
                self.grant(robin, 0)
            finally:
                resume.set()
            response = future.result(timeout=5)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("SEC-07", response.text)
        self.assertNotIn("configuration change", response.text)
        latest = self.audit(jo)["events"][0]
        self.assertEqual((latest["action"], latest["outcome"]), ("search", "invalidated"))
        self.assertIsNone(latest["request_id"])
        self.assert_sources(self.search(alex), ["GEN-01"])

    def test_expiry_during_selection_rechecks_grant_and_session(self):
        robin, alex = self.login("robin"), self.login("alex")
        self.grant(robin, 10)

        def expire(query, hits, model):
            self.now = boundary
            return [hit["doc_id"] for hit in hits]

        for boundary, status in ((NOW + 10, 409), (NOW + 1800, 401)):
            with patch.object(answering, "choose", expire):
                response = self.search(alex)
            self.assertEqual(response.status_code, status)
            self.assertEqual(set(response.json()), {"detail"})

    def test_bad_selector_and_wrong_citation_cannot_return_partial_content(self):
        alex, jo = self.login("alex"), self.login("jo")
        with patch.object(answering, "choose", side_effect=answering.AnswerError("private-marker")):
            failed = self.search(alex)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("private-marker", failed.text)
        with patch.object(answering, "choose", return_value=["GEN-01", "LAW-03"]):
            invalid = self.search(alex)
        self.assertEqual(invalid.status_code, 409)
        self.assertEqual(set(invalid.json()), {"detail"})
        self.assertEqual([e["outcome"] for e in self.audit(jo)["events"][:2]], ["error", "error"])

    def test_audit_request_join_redaction_and_empty_search(self):
        alex, jo = self.login("alex"), self.login("jo")
        result = self.search(alex)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.headers["referrer-policy"], "no-referrer")
        self.assertEqual(result.headers["x-content-type-options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", result.headers["content-security-policy"])
        self.assert_sources(self.search(alex, "unique-private-query-marker"), [])
        exported = self.client.get("/api/audit/export", headers=jo)
        self.assertEqual(exported.status_code, 200)
        self.assertIn("application/x-ndjson", exported.headers["content-type"])
        rows = [json.loads(line) for line in exported.text.splitlines()]
        self.assertEqual(rows, self.audit(jo)["events"])
        empty, success = [r for r in rows if r["action"] == "search"]
        self.assertEqual(empty["outcome"], "empty")
        self.assertEqual(empty["details"]["hits"], [])
        self.assertEqual(success["request_id"], result.json()["request_id"])
        self.assertEqual(success["details"]["citations"], ["SEC-07", "GEN-01"])
        self.assertEqual(success["details"]["hits"], [
            {"doc_id": "SEC-07", "basis": "temporary"},
            {"doc_id": "GEN-01", "basis": "role:staff"},
        ])
        for marker in (ORION, "unique-private-query-marker", "configuration change", "Orion outage notes",
                       alex["Authorization"].split()[1], self.passwords["alex"]):
            self.assertNotIn(marker, exported.text)

    def test_denial_alerts_and_sign_in_throttle_use_separate_windows(self):
        jo, alex = self.login("jo"), self.login("alex")
        for count in range(1, 6):
            result = self.client.post("/api/login", json={"username": "pat", "password": "incorrect"})
            self.assertEqual(result.status_code, 401)
            if count <= 3:
                self.assertEqual(self.client.get("/api/audit", headers=alex).status_code, 403)
            if count == 2:
                self.assertEqual(self.audit(jo)["alerts"], [])
        self.assertEqual(
            self.client.post("/api/login", json={"username": "pat", "password": self.passwords["pat"]}).status_code,
            429,
        )
        alerts = self.audit(jo)["alerts"]
        self.assertEqual([(a["actor"], a["count"]) for a in alerts], [("pat", 5), ("alex", 3)])
        self.now += 61
        self.login("pat")
        self.assertEqual(self.audit(jo)["alerts"], alerts)
        self.now += 240
        self.assertEqual(self.audit(jo)["alerts"], [])

    def test_restart_preserves_audit_and_revocation_but_rotates_signing_key(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "lab.sqlite"
            with TestClient(self.make_app(path)) as first:
                robin = self.login("robin", first)
                self.assertEqual(first.post("/api/grants", headers=robin, json={
                    "user_id": "alex", "doc_id": "SEC-07", "ttl_seconds": 0,
                }).status_code, 204)
            with TestClient(self.make_app(path)) as second:
                self.assertEqual(second.get("/api/grants", headers=robin).status_code, 401)
                staff = self.login("alex", second)
                self.assert_sources(second.post("/api/search", headers=staff, json={"query": ORION}), ["GEN-01"])
                jo = self.login("jo", second)
                history = second.get("/api/audit", headers=jo).json()["events"]
                self.assertEqual([e["action"] for e in history if e["actor"] == "robin"], ["revoke", "login"])
