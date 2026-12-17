# How permission filtering changes search quality

At 10:00 UTC Alex searches for `orion outage update`. Under keyword overlap, the legal memo matches three words, the incident notes match two, and the staff bulletin matches one. Only the bulletin remains accessible. Ranking all documents and filtering the top two leaves Alex with nothing. Applying the same permission rule before ranking returns the bulletin.

## Reproduce the comparison

From the repository root, run these commands with Python and SQLite. No model download is required.

```sh
python benchmark.py
python -m unittest -v tests.test_ranking
```

Check the [aggregate metrics](../reports/retrieval.json) and [query-by-query results](../reports/retrieval_cases.json). The report contains only hand-authored synthetic queries. Production queries would require different handling. The deliberately late filter is confined to [the offline benchmark](../benchmark.py).

## Results

The test set has 16 one-paragraph documents, 48 requests and 34 distinct English queries. The same question appears at different grant boundaries and under different accounts. Each method evaluates the same 36 answerable requests and 12 for which no authorized document is relevant.

| Method | Out-of-scope rows entering ranking | Unauthorized hits / returned | Macro Recall@2 | Relevant hits / returned | Correctly empty |
| --- | ---: | ---: | ---: | ---: | ---: |
| Keyword, filter after top two | 311 | 0 / 28 | 61.11% | 25 / 28 | 10 / 12 |
| Keyword, filter before ranking | 0 | 0 / 35 | 75.00% | 32 / 35 | 10 / 12 |
| Keyword with aliases, filter first | 0 | 0 / 42 | 94.44% | 39 / 42 | 10 / 12 |
| TF-IDF with aliases, filter first | 0 | 0 / 42 | 94.44% | 39 / 42 | 10 / 12 |

**The position of the permission check matters.** Holding the keyword ranker fixed, filtering first recovered the staff bulletin in seven requests. Average recall rose by 13.89 percentage points. The late-filter control still removed all unauthorized hits before display. Its 311 out-of-scope inputs count document–request pairs processed internally, including repeated documents. They represent extra exposure to a component that does not need those rows.

**The alias map explains the measured gain in the vector mode.** For example, the map rewrites “offsite connectivity” to “remote connections”. An additional control applies exactly the same map with simple token overlap. Its ordered results agree with the vector mode on all 48 requests. The experiment provides no evidence that cosine weighting alone improved these results. The alias list and queries were developed together, which limits any inference about future queries.

## What is measured

1. A hand-written oracle lists the documents that each fixture user can read. It independently handles the fixed date, disabled account, unknown user and Alex's 09:00–10:00 grant with an exclusive end. The benchmark compares this set with the actual SQL results on every request. All 48 sets matched. A unit test adds an unexpected role to demonstrate that the check can fail.
2. Each query has manually assigned relevant IDs, independent of authorization. Intersecting those IDs with the oracle yields the expected set for the request. When it is nonempty, recall is the fraction of that set returned in the top two. Macro Recall@2 gives each answerable request equal weight. Repeated questions therefore have more influence than single questions.
3. When that set is empty, the request contributes only to the empty-result measure and overall safety and precision counts. A safe but unrelated document lowers precision. Any returned ID outside the independent permission set counts as unauthorized, even if its text is relevant.
4. [Both rankers](../ranking.py) strip common English function words. The keyword score counts shared distinct terms. The vector mode maps a short fixed set of aliases, then computes sparse cosine similarity. Each term uses binary presence times `1 + ln((N + 1) / (df + 1))`, doubled on the document side if the term occurs in the title. Only authorized rows contribute to N, document frequency and the vocabulary. Scores below 0.15 are dropped and ties use ascending document ID. This small-corpus design recomputes statistics per request and performs a linear scan.

## Where it fails

- “Telecommuting” and “How do I get paid?” miss the remote-access and payroll documents. The map does not cover those phrases.
- “Holiday calendar” retrieves the payroll calendar, and “Can I return a book?” retrieves equipment returns. A shared word can score highly because terms outside the scoped vocabulary disappear from the query vector.
- “Badge incident queue” retrieves the correct incident record plus a less relevant staff replacement guide.

A larger evaluation should freeze the vocabulary and threshold, collect a separate set of user-written questions and include more confusing pairs and empty cases. The current results describe retrieval on these fixtures only. They cannot establish a general leakage rate or the quality of generated answers.
