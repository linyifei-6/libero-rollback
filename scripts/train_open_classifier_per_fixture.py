"""Per-fixture open/closed classifier: one model per fixture/level."""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

import cv2
import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold

SIZE = 48


def features(path: Path) -> list[float]:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    image = cv2.resize(image, (SIZE, SIZE))
    normalized = image.astype(np.float32) / 255.0
    edges = cv2.Canny(image, 50, 150).astype(np.float32) / 255.0
    color = cv2.imread(str(path), cv2.IMREAD_COLOR)
    hsv = cv2.cvtColor(cv2.resize(color, (SIZE, SIZE)), cv2.COLOR_BGR2HSV)
    hist = []
    for channel in range(3):
        values, _ = np.histogram(hsv[..., channel], bins=16, range=(0, 256))
        hist.extend((values / max(1, values.sum())).tolist())
    return [*normalized.reshape(-1).tolist(), *edges.reshape(-1).tolist(), *hist]


def train_one(rows: list[dict], max_neg_ratio: float) -> dict | None:
    positives = [row for row in rows if int(row["label"]) == 1]
    negatives = [row for row in rows if int(row["label"]) == 0]
    if len(positives) < 5 or len(negatives) < 5:
        return None
    limit = int(len(positives) * max_neg_ratio)
    if len(negatives) > limit:
        negatives = random.Random(0).sample(negatives, limit)
    rows = positives + negatives
    X = np.asarray([features(row["path"]) for row in rows])
    y = np.asarray([int(row["label"]) for row in rows])
    groups = np.asarray([row.get("group") or row["case"] for row in rows])
    n_groups = len(set(groups))
    if n_groups < 2:
        return None
    folds = GroupKFold(n_splits=min(4, n_groups))
    cv_true: list[int] = []
    cv_prob: list[float] = []
    for train_idx, test_idx in folds.split(X, y, groups):
        model = HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.08,
            max_depth=4,
            class_weight="balanced",
            random_state=0,
        )
        model.fit(X[train_idx], y[train_idx])
        cv_true.extend(int(v) for v in y[test_idx])
        cv_prob.extend(float(v) for v in model.predict_proba(X[test_idx])[:, 1])
    best_threshold, best_f1 = 0.5, -1.0
    for threshold in [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]:
        tp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p >= threshold)
        fp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 0 and p >= threshold)
        fn = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p < threshold)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        if f1 > best_f1:
            best_threshold, best_f1 = threshold, f1
    model = HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.08, max_depth=4, class_weight="balanced", random_state=0
    )
    model.fit(X, y)
    return {
        "model": model,
        "threshold": best_threshold,
        "samples": len(y),
        "positives": len(positives),
        "cv": {"f1": round(best_f1, 3)},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-neg-ratio", type=float, default=3.0)
    args = parser.parse_args()
    by_fixture: dict[str, list[dict]] = defaultdict(list)
    for dataset in args.dataset:
        for row in csv.DictReader((dataset / "labels.csv").open(encoding="utf-8")):
            row["path"] = dataset / row["image"]
            fixture = row["fixture"].replace("_cabinet_", "_")
            row["fixture"] = fixture
            by_fixture[fixture].append(row)
    models = {}
    metrics = {}
    for fixture, rows in sorted(by_fixture.items()):
        trained = train_one(rows, args.max_neg_ratio)
        if trained is None:
            metrics[fixture] = {"samples": len(rows), "note": "insufficient classes"}
            continue
        models[fixture] = trained
        metrics[fixture] = {
            "samples": trained["samples"],
            "positives": trained["positives"],
            "cv": trained["cv"],
            "threshold": trained["threshold"],
        }
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump({"models": models, "size": SIZE}, args.out / "open_classifier.joblib")
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
