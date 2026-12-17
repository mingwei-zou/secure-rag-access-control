# SecureRAG · Document-level access control

What happens when an employee loses access **while the model is choosing its sources**? SecureRAG filters documents in SQLite before ranking, then rechecks the session and ranked sources immediately before returning a cited answer. If those sources change, the API discards the pending response.

![Alex sees two sources at 09:59:59 and only the staff bulletin one second later](docs/boundary.svg)

[Offline replay](replay.html) · [Retrieval study](docs/retrieval.md) · [Alert analysis](docs/detection.md) · [Automated checks](https://github.com/mingwei-zou/secure-rag-access-control/actions/workflows/check.yml)

## Try it in a minute

Download the repository and open **replay.html** in any browser. Select 09:59:59 and then 10:00:00. This is a recorded walkthrough of the synthetic data. To run the policy directly, use Python 3.12 from the repository root. These commands require only the standard library.

```sh
python demo.py --audit
python -m unittest -v test_lab
python benchmark.py
```

The CLI uses four documents and a fixed UTC clock. The benchmark and web console use 16 documents. All people, events and documents are fictional.

## Try revocation in a live session

Use a fresh virtual environment. On Windows, activate it with `.venv\Scripts\Activate.ps1` in PowerShell. On Linux or macOS use `source .venv/bin/activate`.

```sh
python -m venv .venv
# Activate the environment here.
python -m pip install -r requirements.txt
python server.py
```

Open [localhost:8000](http://127.0.0.1:8000) in three tabs. The server prints random demo passwords in the terminal on startup. Each tab keeps its token in memory.

1. In the first tab, sign in as **alex** and search for `orion outage update`. The initial one-hour grant returns SEC-07 and GEN-01.
2. In the second tab, sign in as **robin**. Revoke Alex's SEC-07 grant. Repeat the first search without signing in again. Only GEN-01 remains. Try a ten-second grant to watch it expire.
3. In the third tab, sign in as **jo** and open **Audit**. Match each request number to the returned document IDs and authorization reasons. Export the events as NDJSON. [Investigate alerts with SPL or KQL](docs/monitoring.md).

To compare role access, search as **pat** from Legal. The legal memo replaces the response team's notes. The grant administrator can manage windows but cannot use the search or audit API.

## Two experiments

| Question | Evidence | Result on synthetic data |
| --- | --- | --- |
| When should the service apply permissions? | [48 requests, 34 queries](reports/retrieval_cases.json) with an independent permission oracle | With keyword scoring fixed, moving authorization before top-2 selection increased macro Recall@2 from **61.11% to 75.00%** across 36 answerable requests. Out-of-scope document–request pairs entering the ranker fell from 311 to zero. |
| Which activity merits review? | [4,480 simulated user-hours](reports/detection.json), split chronologically | On the last 1,120 windows, gradient boosting detected **52 of 74** anomalies with 44 false positives. A fixed denial-count rule found 32 with 53 false positives. |

All retrieval methods returned zero unauthorized documents on these fixtures. The late-filter control still lost valid results. Adding a synonym map raised Recall@2 to 94.44%. A normalized keyword control tied sparse TF-IDF on every ordered result, so these data show no additional benefit from cosine weighting. All methods mistakenly returned a document on two of the twelve unanswerable requests.

The offline classifiers never change permissions. Live alerts use a separate rolling count of denied logins or forbidden operations. The detection study breaks down false alarms, including legitimate quarterly reviews.

## Request path

```mermaid
flowchart TD
    A["Bearer token + question"] --> B["Verify session and live staff role"]
    B --> C["SQL role or valid document grant"]
    C --> D["Rank eligible rows only"]
    D --> E["Select source IDs locally"]
    E --> F{"Session valid and ranked rows unchanged?"}
    F -->|Yes| G["Validate IDs and quote current rows"]
    F -->|No| H["Discard response"]
    G --> I["Commit audit evidence and return"]
```

| Component | Inspect |
| --- | --- |
| Identity and policy | [Signed 30-minute sessions and logout](identity.py), [SQL permissions](eligible.sql) and [grant changes](store.py) |
| Retrieval | [Keyword and TF-IDF rankers](ranking.py) compute statistics only over eligible documents. The deliberately late filter exists only in the [benchmark](benchmark.py). |
| Model boundary | The default answer quotes retrieved rows. An [optional local Ollama selector](docs/answers.md) can choose or abstain. Its free-form text is never displayed. Transport tests use simulated responses. |
| Service and UI | [FastAPI endpoints](server.py), [browser client](static/app.js), [concurrent revocation test](tests/test_server.py) |
| Monitoring | The analyst view shows 100 recent events. Export includes up to 10,000. Logs exclude raw queries, passwords, tokens and document bodies. |

## Reproduce and test

```sh
python -m unittest discover -v
python benchmark.py
python detection.py
python build_replay.py
```

The tests cover permission boundaries, role changes, concurrent revocation during source selection, fabricated citations, session expiry, log redaction and false-positive accounting. [The workflow](.github/workflows/check.yml) runs tests, checks reports and smoke-tests the container.

For a local container with a read-only filesystem, run the following and keep the terminal open. Credentials appear on the attached terminal. The logging driver is disabled for this demo.

```sh
docker build -t securerag .
docker run --rm -it --read-only --cap-drop ALL --security-opt no-new-privileges --log-driver none -p 127.0.0.1:8000:8000 securerag
```

## Trust boundary

This is a single-worker local lab. Use synthetic inputs and keep the server on loopback. Any operator with terminal or database access is trusted. The default database resets on restart. Set `SECURERAG_DB` to a private SQLite path outside the repository to persist grants and audit history. The signing key rotates on every restart. An optional `SECURERAG_PASSWORD_FILE` accepts a private JSON mapping from all five fixture usernames, including disabled user `lee`, to distinct 16–128 character passwords.

A fresh decision can prevent future responses. It cannot erase previously delivered copies, revoke already submitted model context or guarantee a change after the final check but before network delivery. The client clears displayed results at their scheduled expiry and rechecks on the next request. There is no push invalidation, conversation memory or answer cache.

This project uses sparse local vectors and a small curated vocabulary. Its tests do not establish safety on arbitrary corpora. Before handling real data, review document classification, replace the lab identity provider, isolate audit storage, require TLS and validate any model's data retention and hosting policy.
