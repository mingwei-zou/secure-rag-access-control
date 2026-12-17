# Investigate an access alert

Sign in as the lab analyst `jo` and use the authenticated `GET /api/audit/export` endpoint. Each line is one JSON event. Restrict access to the file because actors and document IDs reveal activity. Keep the original export separate from your investigation notes.

The examples assume **one lab database** and remove repeated event IDs from overlapping exports. For multiple databases, add a source identifier before deduplication. Both queries use event time in UTC. Adjust the time picker to include the export, and replace the current time with the end of the investigation window when replaying older data. These templates have not been run in Splunk or Microsoft Sentinel.

## Reproduce the five-minute alert

Count denied logins and denied protected actions separately for each actor. Three events of the same type in the last five minutes trigger an alert. Two failed logins plus one forbidden action do not meet either threshold.

### Splunk SPL

Assume index `secure_rag`, sourcetype `lab:access`, one JSON object per event in `_raw`, and no duplicate automatic JSON field extraction.

```spl
index=secure_rag sourcetype="lab:access"
| spath
| eval event_time=tonumber(ts), window_end=floor(now())
| where event_time>=window_end-300 AND event_time<=window_end
| where outcome="denied" AND (action="login" OR action="forbidden")
| dedup event_id
| stats count AS denials min(event_time) AS first_utc max(event_time) AS last_utc values(event_id) AS evidence BY actor action
| where denials>=3
| sort - denials
```

### Microsoft Sentinel KQL

Assume a custom Log Analytics table `SecureRag_CL` with numeric `ts` (Unix seconds), `event_id` and nullable `request_id`, string `actor`, `action`, `outcome`, and dynamic `details`. Map these fields at ingestion. `TimeGenerated` is used solely to select one copy per event ID.

```kusto
let window_end = bin(now(), 1s);
SecureRag_CL
| extend event_time = unixtime_seconds_todatetime(ts)
| where event_time between ((window_end - 5m) .. window_end)
| where outcome == "denied" and action in ("login", "forbidden")
| summarize arg_max(TimeGenerated, *) by event_id
| summarize denials = count(), first_utc = min(event_time), last_utc = max(event_time),
            evidence = make_set(event_id) by actor, action
| where denials >= 3
| order by denials desc
```

## Triage the evidence

1. Record the actor, action, time range and event IDs. Check adjacent `login` successes, throttles and logout events. A name supplied during a failed login alone cannot establish identity.
2. Reconstruct any permission changes. On `grant` and `revoke`, the actor made the change and `details.user_id` identifies the affected user. Check `details.doc_id` and the grant's `ttl_seconds`. Compare the expiry with the next search and check for independent role access.
3. For each successful search, correlate the `request_id` with `details.hits`. Each hit provides a document ID and authorization basis. An `empty` search does not prove a denial. Investigate `invalidated` or `error` outcomes separately.
4. Document expected activity or escalate unexplained access with the event IDs, request IDs and policy evidence. Keep alert triage separate from the [offline anomaly experiment](detection.md).
