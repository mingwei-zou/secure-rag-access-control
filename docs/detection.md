# What should an analyst investigate?

A burst of access denials can mean an employee is still learning which documents they can open. In this simulation, 42 of the fixed rule's 53 false alarms came from onboarding. A second problem appears when a user collects many sensitive documents with few denials. The same rule missed 30 of 39 such windows.

This offline experiment measures how four methods handle those two cases. It runs on synthetic events independently of the web application's audit stream. The models never grant or block access.

## Reproduce

Run from the repository root after installing the Python dependencies.

```sh
python detection.py
python -m unittest -v tests.test_detection
```

The first command rebuilds [the JSON report](../reports/detection.json). The [experiment](../detection.py) uses seed 1729 and limits numerical libraries to one thread. Tiny score differences are possible across library builds.

## How the data is made

Each of 80 fictional users has one active hour per day for 56 days. A scenario is drawn before generating individual access events. Routine work, quarterly reviews and onboarding are benign. Unusual denials and unusual collection are positive cases. Users differ in activity level. Workload increases gradually over time, and the generator varies request volume, denial probability and document sensitivity within each scenario.

The model sees five features per user-hour. These are request count, the proportion explicitly denied, the number of distinct departments accessed or requested, the fraction of requests for sensitive documents, and an indicator for hours outside 08:00–18:00. Department zero represents the user's own department. An empty search by itself gives no evidence of a denial. The simulator generates explicit decisions and sensitivity labels that a real deployment would have to obtain from trusted telemetry.

User identity, date and scenario labels are excluded from the feature matrix. The chronological split tests future activity by the same users.

| Days | User-hours | Purpose |
| --- | ---: | --- |
| 1–28 | 2,240 | Fit models. Only logistic regression uses feature scaling, fitted on this interval. |
| 29–42 | 1,120 | Choose learned score cutoffs by highest F1. Ties favor fewer alerts. |
| 43–56 | 1,120 | Evaluate fixed settings once on 74 positive and 1,046 benign windows. |

The fixed rule flags five or more explicit denials. Isolation Forest fits the unlabeled training mixture, then uses labeled validation data for cutoff selection. Its anomaly score is the negative of scikit-learn's `score_samples`. Logistic regression uses balanced class weights and gradient boosting uses 60 depth-two trees. Both use the positive-class probability as a ranking score. Scores at or above the cutoff trigger alerts.

## Holdout results

| Method | Alerts | True positives | False positives | Missed positives | Precision | Recall | F1 | False positive rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed rule | 85 | 32 | 53 | 42 | 37.6% | 43.2% | 0.403 | 5.1% |
| Isolation Forest | 144 | 52 | 92 | 22 | 36.1% | 70.3% | 0.477 | 8.8% |
| Logistic regression | 110 | 55 | 55 | 19 | 50.0% | 74.3% | 0.598 | 5.3% |
| Gradient boosting | 96 | 52 | 44 | 22 | 54.2% | 70.3% | 0.612 | 4.2% |

Precision divides true positives by all alerts. Recall divides them by 74. The false positive rate divides false alerts by 1,046. F1 is the harmonic mean of precision and recall. Undefined ratios are recorded as zero.

**How much does cutoff choice matter?** Applying the validation procedure to the count rule selected four denials. On the final interval, this caught six additional positives at the cost of 21 additional false alarms, for F1 of 0.409. See `rule_sensitivity` in the JSON.

**Which alerts deserve a closer look?** Gradient boosting caught the same 52 positives in aggregate as Isolation Forest while sending 48 fewer alerts. Logistic regression caught three more positives than boosting and added 11 false alarms. Whether that trade is worthwhile depends on analyst capacity and the cost of a miss. Of boosting's 44 false alarms, 27 came from legitimate quarterly reviews. An analyst could check approved review assignments before escalating these cases.

## Limits

The generator defines what counts as suspicious. All periods use the same profiles, with overlapping behaviors and modest workload drift. The exercise cannot establish incident detection rates in an enterprise, a stable ranking across seeds or effectiveness for unseen users. The gap between the two supervised models is small on 74 positives. Before using a score for triage, validate it on appropriately authorized and independently labeled events with realistic prevalence, incomplete telemetry and a fixed alert budget.
