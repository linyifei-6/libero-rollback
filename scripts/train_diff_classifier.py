"""Train open/close/turnon classifiers on current-vs-reference difference maps."""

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

SIZE = 128
GRID = 8


def diff_features(current: np.ndarray, reference: np.ndarray) -> list[float]:
    current = cv2.resize(current, (SIZE, SIZE))
    reference = cv2.resize(reference, (SIZE, SIZE))
    gray_current = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    gray_reference = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    diff = np.abs(gray_current - gray_reference)
    cell = SIZE // GRID
    values: list[float] = []
    for gy in range(GRID):
        for gx in range(GRID):
            block = diff[gy * cell : (gy + 1) * cell, gx * cell : (gx + 1) * cell]
            values.append(float(block.mean()))
            values.append(float((block > 0.15).mean()))
    color_diff = np.abs(current.astype(np.float32) - reference.astype(np.float32)) / 255.0
    values.extend(float(color_diff[..., channel].mean()) for channel in range(3))
    values.extend([float(diff.mean()), float(diff.max()), float(diff.std())])
    return values


def load_rows(dataset: Path) -> list[dict]:
    rows = list(csv.DictReader((dataset / "labels.csv").open(encoding="utf-8")))
    by_pair: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    for row in rows:
        by_pair[(row["case"], row["variation"])][row["state"]] = row
    result = []
    for (case, variation), pair in by_pair.items():
        reference_row = pair.get("closed") or pair.get("off")
        if reference_row is None:
            continue
        reference = cv2.imread(str(dataset / reference_row["image"]))
        for state, row in pair.items():
            current = cv2.imread(str(dataset / row["image"]))
            if current is None or reference is None:
                continue
            result.append(
                {
                    "fixture": row["fixture"].replace("_cabinet_", "_"),
                    "label": int(row["label"]),
                    "group": f"{case}-v{variation}",
                    "features": diff_features(current, reference),
                }
            )
    return result


def train_one(rows: list[dict]) -> dict | None:
    positives = [r for r in rows if r["label"] == 1]
    negatives = [r for r in rows if r["label"] == 0]
    if len(positives) < 5 or len(negatives) < 5:
        return None
    if len(negatives) > 3 * len(positives):
        negatives = random.Random(0).sample(negatives, 3 * len(positives))
    rows = positives + negatives
    X = np.asarray([r["features"] for r in rows])
    y = np.asarray([r["label"] for r in rows])
    groups = np.asarray([r["group"] for r in rows])
    n_groups = len(set(groups))
    folds = GroupKFold(n_splits=min(4, n_groups))
    cv_true: list[int] = []
    cv_prob: list[float] = []
    for train_idx, test_idx in folds.split(X, y, groups):
        model = HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.08, max_depth=4, class_weight="balanced", random_state=0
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
        "cv_f1": round(best_f1, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows: list[dict] = []
    for dataset in args.dataset:
        rows.extend(load_rows(dataset))
    by_fixture: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_fixture[row["fixture"]].append(row)
    models, metrics = {}, {}
    for fixture, items in sorted(by_fixture.items()):
        trained = train_one(items)
        if trained is None:
            metrics[fixture] = {"samples": len(items), "note": "insufficient classes"}
            continue
        models[fixture] = {k: trained[k] for k in ("model", "threshold")}
        metrics[fixture] = {k: trained[k] for k in ("samples", "positives", "cv_f1")}
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump({"models": models, "size": SIZE, "grid": GRID}, args.out / "diff_classifier.joblib")
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
