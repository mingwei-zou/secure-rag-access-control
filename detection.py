"""Rebuild the independent synthetic alert benchmark with python detection.py."""
import json
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import NamedTuple

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, IsolationForest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_recall_curve
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

SEED = 1729
REPORT = Path(__file__).resolve().parent / "reports" / "detection.json"
FEATURES = ("requests", "denied_fraction", "departments", "sensitive_fraction", "after_hours")


class Profile(NamedTuple):
    weight: int
    positive: bool
    volume: int
    deny: float
    cross_department: float
    sensitive: float
    after_hours: float


# Latent scenarios supply labels. All generate the same kind of observable event.
PROFILES = {
    "routine": Profile(76, False, 11, .03, .05, .14, .10),
    "quarterly_review": Profile(10, False, 26, .06, .26, .40, .20),
    "onboarding": Profile(6, False, 13, .25, .17, .12, .10),
    "unusual_denials": Profile(4, True, 17, .34, .32, .34, .40),
    "unusual_collection": Profile(4, True, 23, .08, .26, .54, .43),
}


class Event(NamedTuple):
    department: int
    denied: bool
    sensitive: bool


@dataclass(frozen=True)
class Window:
    day: int
    actor: int
    scenario: str
    features: tuple
    denials: int

    @property
    def positive(self):
        return PROFILES[self.scenario].positive


def aggregate(events, hour):
    """Summarize one active user-hour. A denial is an explicit access decision."""
    n = len(events)
    denied = sum(e.denied for e in events)
    features = (
        n, denied / n, len({e.department for e in events}),
        sum(e.sensitive for e in events) / n, int(hour < 8 or hour >= 18),
    )
    return features, denied


def simulate(seed=SEED, actors=80, days=56):
    rng = Random(seed)
    activity = [rng.uniform(.65, 1.35) for _ in range(actors)]
    weights = [p.weight for p in PROFILES.values()]
    for day in range(1, days + 1):
        for actor, level in enumerate(activity):
            name = rng.choices(list(PROFILES), weights=weights)[0]
            p = PROFILES[name]
            hour = rng.choice((6, 7, 18, 21)) if rng.random() < p.after_hours else rng.randrange(8, 18)
            # Workload grows slowly, even for normal users. Session noise creates overlap.
            volume = p.volume * level * (1 + .004 * (day - 1))
            n = max(1, round(volume * rng.lognormvariate(0, .40)))
            deny = p.deny * rng.uniform(.55, 1.45)
            sensitive = p.sensitive * rng.uniform(.65, 1.35)
            events = [
                Event(
                    rng.randint(1, 5) if rng.random() < p.cross_department else 0,
                    rng.random() < deny,
                    rng.random() < sensitive,
                )
                for _ in range(n)
            ]
            features, denials = aggregate(events, hour)
            yield Window(day, actor, name, features, denials)


def split(windows):
    return (
        [w for w in windows if w.day <= 28],
        [w for w in windows if 29 <= w.day <= 42],
        [w for w in windows if w.day > 42],
    )


def arrays(windows):
    return np.array([w.features for w in windows]), np.array([w.positive for w in windows])


def choose_threshold(labels, scores):
    """Maximize validation F1. Prefer the highest cutoff when F1 ties."""
    p, r, cutoffs = precision_recall_curve(labels, scores)
    f1 = 2 * p[:-1] * r[:-1] / np.maximum(p[:-1] + r[:-1], 1e-15)
    return float(cutoffs[np.flatnonzero(f1 == f1.max())[-1]])


def metrics(truth, predicted):
    tn, fp, fn, tp = map(int, confusion_matrix(truth, predicted, labels=[False, True]).ravel())

    def ratio(a, b):
        return round(a / b, 6) if b else 0.0

    return {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn), "false_positive_rate": ratio(fp, fp + tn),
    }


def summarize(name, threshold, scores, test):
    alerts = scores >= threshold
    return {
        "name": name, "threshold": threshold,
        **metrics([w.positive for w in test], alerts),
        "alerts_by_scenario": {
            key: int(sum(alert for w, alert in zip(test, alerts) if w.scenario == key))
            for key in PROFILES
        },
    }


def evaluate(seed=SEED):
    train, validation, test = split(list(simulate(seed)))
    x_train, y_train = arrays(train)
    x_val, y_val = arrays(validation)
    x_test, _ = arrays(test)
    denial_counts = np.array([w.denials for w in test])
    results = [summarize("Rule baseline", 5, denial_counts, test)]
    tuned_rule = choose_threshold(y_val, np.array([w.denials for w in validation]))
    models = {
        "Isolation Forest": IsolationForest(n_estimators=100, random_state=seed, n_jobs=1),
        "Logistic regression": make_pipeline(
            StandardScaler(), LogisticRegression(class_weight="balanced", random_state=seed)
        ),
        "Gradient boosting": GradientBoostingClassifier(
            n_estimators=60, max_depth=2, min_samples_leaf=12, random_state=seed
        ),
    }
    with threadpool_limits(limits=1):
        for name, model in models.items():
            if isinstance(model, IsolationForest):
                model.fit(x_train)
                # scikit-learn assigns lower scores to more unusual samples.
                val_scores = -model.score_samples(x_val)
                test_scores = -model.score_samples(x_test)
            else:
                model.fit(x_train, y_train)
                val_scores = model.predict_proba(x_val)[:, 1]
                test_scores = model.predict_proba(x_test)[:, 1]
            threshold = choose_threshold(y_val, val_scores)
            results.append(summarize(name, threshold, test_scores, test))

    return {
        "source": "Synthetic user-hours, offline benchmark",
        "seed": seed, "features": list(FEATURES),
        "train_windows": len(train), "validation_windows": len(validation),
        "test_windows": len(test), "test_positives": sum(w.positive for w in test),
        "test_by_scenario": {
            key: sum(w.scenario == key for w in test) for key in PROFILES
        },
        "models": results,
        "rule_sensitivity": summarize(
            "Validation-tuned denial count", int(tuned_rule), denial_counts, test
        ),
    }


if __name__ == "__main__":
    report = evaluate()
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Offline synthetic holdout: {report['test_positives']} positives in "
          f"{report['test_windows']} user-hours")
    print(f"{'Method':22}  Precision  Recall      F1     FPR")
    for row in report["models"]:
        print(f"{row['name']:22}  {row['precision']:9.1%}  {row['recall']:6.1%}"
              f"  {row['f1']:6.1%}  {row['false_positive_rate']:6.1%}")
