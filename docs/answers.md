# From authorized hits to a cited answer

A search for `orion outage update` can return the staff bulletin and the incident team's notes. If the grant expires during inference, even a perfectly formatted citation to the notes is stale. The server must check the current permissions before rendering.

## The contract

1. Pass only the ranked, authorized rows for this request into [`choose`](../answering.py). The default selector keeps their order. It makes no model call. With zero hits both modes immediately return an empty list.
2. The optional local model receives the current question and the IDs, titles and bodies of these rows. It can rank a subset or abstain. Its entire allowed output is one JSON object such as `{"citations":["GEN-01"]}`. Each ID must be unique and in the authorized hit list. The parser rejects duplicate keys, extra fields, partial completions and unknown IDs.
3. Recheck access against the database after selection. Give [`render`](../answering.py) the freshly authorized hits. It checks every selected ID again and builds each quote from the corresponding current database body. A stale selection raises `AnswerError` before any quotes are returned. The caller can discard the selection and start a new search.
4. Treat the resulting text as untrusted data in any UI. The selector has no tools and cannot supply prose, HTML or URLs to the renderer.

For example, the quote for `GEN-01` comes from the SQLite fixture. Both modes produce the same quote when they choose this document.

```json
[{"citation":"GEN-01","text":"The service is back online."}]
```

These properties constrain which rows can appear in the answer. They cannot ensure relevance, identify an incorrectly classified source or prevent a malicious document from influencing the choice among valid IDs. Revocation also cannot recall content already delivered to an authorized reader or sent to the local service.

## Optional local selection

Leave `SECURERAG_MODEL` unset for the reproducible default. To experiment with an installed model, use a trusted local Ollama daemon in the same network namespace as the web process. Enable [local-only mode](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) by setting `OLLAMA_NO_CLOUD=1` **on the daemon**, restart it and verify that cloud features are disabled. Select a preinstalled local model with [structured output support](https://docs.ollama.com/capabilities/structured-outputs). Use only synthetic data.

For example, if `llama3.2:3b` is already installed, set the variable in the terminal used to start the web app, then run the normal web startup command.

| Shell | Enable | Return to offline mode |
| --- | --- | --- |
| Bash | `export SECURERAG_MODEL=llama3.2:3b` | `unset SECURERAG_MODEL` |
| PowerShell | `$env:SECURERAG_MODEL = "llama3.2:3b"` | `Remove-Item Env:SECURERAG_MODEL` |

Restart the web app after changing this variable. A separate model process on a Docker host is outside a normal container's loopback interface. Run the optional test natively. The application never pulls a model, follows redirects or reads proxy settings. The only HTTP destination is `http://127.0.0.1:11434/api/chat`. The service must be trusted independently to keep requests local and avoid persistence. The client sends a fresh message list each time.

The adapter allows two seconds to connect and eight seconds for an individual read, checks elapsed time at chunk boundaries and accepts up to 16 KiB of uncompressed response data. A cold start may exceed these limits. A timeout or invalid response produces a generic error without passing through the daemon's response body.

## Verify the boundary

```sh
python -m unittest tests.test_answering -v
```

The tests put a unique marker inside the temporarily granted document. They inspect the exact bytes the HTTP client would send before and after expiry. Only the first request may contain the marker. They also replay a previously valid selection after access expires and verify that the entire stale selection fails. Transport tests use synthetic responses via `httpx.MockTransport`. They check how the application handles model outputs. Measuring model accuracy or resilience to prompt injection would require a separate live evaluation.
