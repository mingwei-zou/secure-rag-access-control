"""Exercise the real parser and renderer against a mock loopback transport."""

from contextlib import contextmanager
import json
import unittest
from unittest.mock import patch

import httpx

import answering
from answering import AnswerError, choose, render
import lab


QUERY = "orion outage update"
TAG = "llama3.2:3b"
MARKER = "ORION-SYNTHETIC-7X19"


def response(content, finish="stop"):
    return json.dumps({
        "done": True,
        "done_reason": finish,
        "message": {"role": "assistant", "content": content},
    }).encode()


@contextmanager
def local_stub(reply, status=200, headers=None):
    calls = []
    real_client = httpx.Client

    def handler(request):
        calls.append(request)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(reply))

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    with patch.object(answering.httpx, "Client", client):
        yield calls


class Answers(unittest.TestCase):
    def setUp(self):
        self.db = lab.database()
        self.addCleanup(self.db.close)
        self.db.execute("UPDATE documents SET body=? WHERE doc_id='SEC-07'", (MARKER,))
        self.before = self.hits("09:59:59")
        self.after = self.hits("10:00:00")

    def hits(self, clock):
        rows = self.db.execute(lab.ELIGIBLE, {"user": "alex", "at": lab.utc(clock)})
        return [dict(r) for r in lab.rank(rows, QUERY, 2)]

    def test_offline_quotes_and_no_model_call_for_empty_scope(self):
        with patch.object(answering.httpx, "Client") as client:
            self.assertEqual(choose(QUERY, self.before), ["SEC-07", "GEN-01"])
            self.assertEqual(choose(QUERY, [], TAG), [])
            self.assertEqual(render([], []), [])
            client.assert_not_called()
        self.assertEqual(render(self.after, ["GEN-01"]), [
            {"citation": "GEN-01", "text": "The service is back online."}
        ])

    def test_selector_may_reorder_or_abstain(self):
        for ids in (["GEN-01", "SEC-07"], ["GEN-01"], []):
            with self.subTest(ids=ids), local_stub(response(json.dumps({"citations": ids}))):
                selection = choose(QUERY, self.before, TAG)
                self.assertEqual([row["citation"] for row in render(self.before, selection)], ids)

    def test_fresh_context_excludes_expired_rows_and_policy_metadata(self):
        with local_stub(response('{"citations":["GEN-01"]}')) as calls:
            choose("earlier query", self.before, TAG)
            selected = choose(QUERY, self.after, TAG)
        self.assertEqual(len(calls), 2)
        self.assertIn(MARKER, calls[0].content.decode())
        req = calls[1]
        self.assertEqual(str(req.url), "http://127.0.0.1:11434/api/chat")
        self.assertEqual(req.method, "POST")
        payload = json.loads(req.content)
        self.assertFalse(payload["stream"])
        self.assertEqual(len(payload["messages"]), 2)
        self.assertEqual(payload["format"]["properties"]["citations"]["items"]["enum"], ["GEN-01"])
        user_data = json.loads(payload["messages"][-1]["content"])
        self.assertEqual(user_data["question"], QUERY)
        self.assertEqual(set(user_data["documents"][0]), {"doc_id", "title", "body"})
        for text in (MARKER, "SEC-07", "LAW-03", "earlier query", "role:staff", "alex"):
            self.assertNotIn(text, req.content.decode())
            self.assertNotIn(text, json.dumps(render(self.after, selected)))

    def test_stale_selection_rejected_as_a_whole(self):
        with local_stub(response('{"citations":["GEN-01","SEC-07"]}')):
            old = choose(QUERY, self.before, TAG)
        with self.assertRaises(AnswerError):
            render(self.after, old)
        # A fresh row's body takes precedence over any earlier snapshot.
        fresh = [dict(self.after[0], body="Updated staff message.")]
        self.assertEqual(render(fresh, ["GEN-01"])[0]["text"], "Updated staff message.")

    def test_render_checks_without_trusting_model_or_caller(self):
        for ids in (["LAW-03"], ["GEN-01", "GEN-01"], ["GEN-01", "SEC-07"], None, [1], "GEN-01"):
            with self.subTest(ids=ids), self.assertRaises(AnswerError):
                render(self.after, ids)
        with self.assertRaises(AnswerError):
            render(self.after * 2, ["GEN-01"])

    def test_untrusted_model_output_never_becomes_answer_text(self):
        for content in (
            MARKER,
            '{"citations":["LAW-03"]}',
            '{"citations":["GEN-01","GEN-01"]}',
            '{"citations":["GEN-01",{}]}',
            '{"citations":true}',
            '{"citations":["LAW-03"],"citations":[]}',
            '{"citations":[],"text":"' + MARKER + '"}',
            '{"citations":["GEN-01"]} ' + MARKER,
            '["GEN-01"]',
            '{}',
        ):
            with self.subTest(content=content), local_stub(response(content)):
                with self.assertRaises(AnswerError) as err:
                    choose(QUERY, self.before, TAG)
                self.assertNotIn(MARKER, str(err.exception))

    def test_http_failure_and_invalid_envelopes_fail_closed(self):
        valid = response('{"citations":["GEN-01"]}')
        for reply, status, headers in (
            (valid, 307, {"location": "https://invalid.example/"}),
            (valid, 503, None),
            (valid, 200, {"content-encoding": "gzip"}),
            (valid + b" " * 16_384, 200, None),
            (response('{"citations":[]}', finish="length"), 200, None),
            (b"{}", 200, None),
            (b"\xff", 200, None),
            (httpx.ReadTimeout("synthetic timeout"), 200, None),
        ):
            with self.subTest(status=status), local_stub(reply, status, headers) as calls:
                with self.assertRaises(AnswerError):
                    choose(QUERY, self.after, TAG)
                self.assertEqual(len(calls), 1)

    def test_slow_response_is_rejected_at_chunk_boundary(self):
        reply = response('{"citations":["GEN-01"]}')
        with local_stub(reply), patch.object(answering, "monotonic", side_effect=[0, 9]):
            with self.assertRaises(AnswerError):
                choose(QUERY, self.after, TAG)

    def test_rejects_invalid_model_configuration_before_transport(self):
        with patch.object(answering.httpx, "Client") as client:
            for tag in ("", "foo:cloud", "foo-cloud", "https://invalid.example", "a/b", 1):
                with self.subTest(tag=tag), self.assertRaises(AnswerError):
                    choose(QUERY, self.after, tag)
            client.assert_not_called()
