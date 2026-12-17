-- Analyst view of this demo's requests, including zero-result searches.
SELECT a.request_id, a.user_id, datetime(a.at_utc, 'unixepoch') AS utc,
       a.policy, a.result_count, h.position, h.doc_id, h.basis
FROM audit AS a LEFT JOIN audit_hits AS h USING (request_id)
ORDER BY a.request_id, h.position;
