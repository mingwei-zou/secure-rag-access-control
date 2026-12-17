"""Checks for the standalone synthetic benchmark."""
from dataclasses import replace
import unittest
from unittest.mock import patch

import detection as d


class DetectionTests(unittest.TestCase):
    def test_aggregate_uses_observables_only(self):
        events = [d.Event(0, False, True), d.Event(2, True, False), d.Event(0, True, True)]
        self.assertEqual(d.aggregate(events, 8), ((3, 2 / 3, 2, 2 / 3, 0), 2))
        self.assertEqual(d.aggregate(events, 18)[0][-1], 1)
        self.assertEqual(d.aggregate(events, 7)[0][-1], 1)
        self.assertEqual(len(d.FEATURES), len(d.aggregate(events, 12)[0]))

    def test_reproducible_and_disjoint_windows(self):
        windows = list(d.simulate(7, actors=4))
        self.assertEqual(windows, list(d.simulate(7, actors=4)))
        self.assertEqual(len({(w.day, w.actor) for w in windows}), len(windows))
        train, validation, test = d.split(windows)
        self.assertEqual(len(train) + len(validation) + len(test), len(windows))
        self.assertLess(max(w.day for w in train), min(w.day for w in validation))
        self.assertLess(max(w.day for w in validation), min(w.day for w in test))

    def test_threshold_tie_prefers_fewer_alerts(self):
        # Both the top score alone and all four observations yield F1 = 2/3.
        self.assertEqual(d.choose_threshold([1, 0, 0, 1], [.9, .8, .7, .6]), .9)

    def test_metrics_and_zero_denominators(self):
        r = d.metrics([1, 1, 0, 0, 0], [1, 0, 1, 0, 0])
        self.assertEqual((r["tp"], r["fp"], r["tn"], r["fn"]), (1, 1, 2, 1))
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (.5, .5, .5))
        self.assertAlmostEqual(r["false_positive_rate"], 1 / 3, places=6)
        self.assertEqual(d.metrics([0], [0])["f1"], 0)

    def test_holdout_labels_do_not_affect_thresholds_or_alert_counts(self):
        # Preserve feature values but mark every held-out window benign.
        train, validation, test = d.split(list(d.simulate()))
        blinded = [replace(w, scenario="routine") for w in test]
        with patch.object(d, "split", return_value=(train, validation, test)):
            original = d.evaluate()
        with patch.object(d, "split", return_value=(train, validation, blinded)):
            alternate = d.evaluate()
        self.assertEqual(len(original["models"]), 4)
        self.assertGreater(original["test_positives"], 0)
        self.assertEqual(alternate["test_positives"], 0)
        original_rows = [*original["models"], original["rule_sensitivity"]]
        alternate_rows = [*alternate["models"], alternate["rule_sensitivity"]]
        for a, b in zip(original_rows, alternate_rows, strict=True):
            with self.subTest(model=a["name"]):
                self.assertEqual(a["threshold"], b["threshold"])
                self.assertEqual(a["tp"] + a["fp"], b["fp"])
                self.assertEqual(a["tp"] + a["fn"], original["test_positives"])
                self.assertEqual(sum(a["alerts_by_scenario"].values()), b["fp"])
                self.assertEqual(sum(a[k] for k in ("tp", "fp", "tn", "fn")), len(test))
