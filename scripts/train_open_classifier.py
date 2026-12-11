"""Train an open/closed fixture classifier from scripted image pairs."""

from __future__ import annotations

import argparse
import csv
import json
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-neg-ratio", type=float, default=3.0)
    parser.add_argument("--per-fixture", action="store_true")
    args = parser.parse_args()
    rows = []
    for dataset in args.dataset:
        for row in csv.DictReader((dataset / "labels.csv").open(encoding="utf-8")):
            row["path"] = dataset / row["image"]
            rows.append(row)
    positives = [row for row in rows if int(row["label"]) == 1]
    negatives = [row for row in rows if int(row["label"]) == 0]
    limit = int(len(positives) * args.max_neg_ratio)
    if len(negatives) > limit:
        import random

        negatives = random.Random(0).sample(negatives, limit)
    rows = positives + negatives
    X = np.asarray([features(row["path"]) for row in rows])
    y = np.asarray([int(row["label"]) for row in rows])
    groups = np.asarray([row["case"] for row in rows])

    folds = GroupKFold(n_splits=min(4, len(set(groups))))
    tp = fp = fn = tn = 0
    cv_true: list[int] = []
    cv_prob: list[float] = []
    for train_idx, test_idx in folds.split(X, y, groups):
        model = HistGradientBoostingClassifier(
            max_iter=200, learning_rate=0.08, max_depth=4, class_weight="balanced", random_state=0
        )
        model.fit(X[train_idx], y[train_idx])
        probability = model.predict_proba(X[test_idx])[:, 1]
        cv_true.extend(int(v) for v in y[test_idx])
        cv_prob.extend(float(v) for v in probability)
        predicted = (probability >= 0.5).astype(int)
        tp += int(((predicted == 1) & (y[test_idx] == 1)).sum())
        fp += int(((predicted == 1) & (y[test_idx] == 0)).sum())
        fn += int(((predicted == 0) & (y[test_idx] == 1)).sum())
        tn += int(((predicted == 0) & (y[test_idx] == 0)).sum())

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    best_threshold = 0.5
    best_f1 = -1.0
    for threshold in [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]:
        t_tp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p >= threshold)
        t_fp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 0 and p >= threshold)
        t_fn = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p < threshold)
        t_precision = t_tp / (t_tp + t_fp) if t_tp + t_fp else 0.0
        t_recall = t_tp / (t_tp + t_fn) if t_tp + t_fn else 0.0
        t_f1 = (
            2 * t_precision * t_recall / (t_precision + t_recall)
            if t_precision + t_recall
            else 0.0
        )
        if t_f1 > best_f1:
            best_f1 = t_f1
            best_threshold = threshold
    model = HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.08, max_depth=4, class_weight="balanced", random_state=0
    )
    model.fit(X, y)
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {"model": model, "size": SIZE, "threshold": best_threshold},
        args.out / "open_classifier.joblib",
    )
    metrics = {
        "samples": len(y),
        "cases": len(set(groups)),
        "cv": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "threshold": best_threshold,
        },
    }
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
