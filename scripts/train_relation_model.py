"""Extract features from GT-labelled episodes and train relation models.

The hand-written thresholds could not separate "held above" from "placed on";
this script learns the mapping from 2-D geometry + proprioception to the
simulator's atom truth, with leave-episode-out cross validation to avoid
memorising the same episode.

Usage::

    PYTHONPATH=experiments python scripts/train_relation_model.py \
      --run runs/libero-40-masks-20261210 --out runs/relation-model-20261210 \
      --config configs/rtmdet_ins_tiny_libero27.py \
      --weights work_dirs/rtmdet_ins_tiny_libero27/epoch_12.pth --device 0
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict, deque
from pathlib import Path

import cv2
import joblib
import numpy as np
import yaml
from edge_perception.detector import DetectorConfig, RTMDetSegmenter
from edge_perception.relation_features import (
    GRASP_FEATURES,
    PAIR_FEATURES,
    TEMPORAL_FEATURES,
    grasp_features,
    pair_features,
    project_eef,
    temporal_features,
    type_of,
)
from edge_perception.tracker import ByteTracker
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import precision_recall_fscore_support
from sklearn.model_selection import GroupKFold


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _aperture(row: dict) -> float | None:
    qpos = row.get("robot0_gripper_qpos")
    if qpos is None:
        return None
    return float(np.abs(np.asarray(qpos, dtype=float)).sum())


def extract(
    run: Path,
    segmenter,
    *,
    positive_stride: int,
    negative_stride: int,
    max_frames: int,
    use_temporal: bool,
) -> list[dict]:
    classes = [
        entry["name"]
        for entry in yaml.safe_load(
            Path("configs/libero-object-labels.yaml").read_text(encoding="utf-8")
        )["classes"]
    ]
    rows: list[dict] = []
    episodes = sorted(run.glob("*/*/seed-*/summary.json"))
    for episode_index, summary_path in enumerate(episodes):
        episode = summary_path.parent
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        camera = None
        camera_path = episode / "camera.json"
        if camera_path.is_file():
            camera = json.loads(camera_path.read_text(encoding="utf-8"))["cameras"][
                "agentview"
            ]
        targets: list[tuple[str, str, str]] = []
        for atom in summary.get("goal_atoms") or []:
            predicate = str(atom[0]).lower()
            if predicate in {"on", "in"} and len(atom) >= 3:
                obj = type_of(str(atom[1]), classes)
                fixture = type_of(str(atom[2]), classes)
                if obj and fixture:
                    targets.append((predicate, obj, fixture))
        if not targets:
            continue

        observations = _read_jsonl(episode / "observations.jsonl")
        observations = [
            row
            for row in observations
            if row.get("event") == "step" and row.get("images", {}).get("agentview")
        ]
        gt = {
            (row.get("phase"), row.get("step")): row
            for row in _read_jsonl(episode / "ground_truth.jsonl")
            if row.get("event") == "step"
        }

        tracker = ByteTracker(min_hits=1)
        centers: dict[int, tuple[float, float]] = {}
        stable: Counter[int] = Counter()
        history: dict[tuple[str, str, str], deque] = defaultdict(lambda: deque(maxlen=5))
        frames = 0
        for row in observations:
            if max_frames and frames >= max_frames:
                break
            gt_row = gt.get((row.get("phase"), row.get("step")))
            if gt_row is None:
                continue
            step = int(row.get("step", 0))
            atoms = gt_row.get("atoms") or []
            positive = any(
                str(atom["atom"][0]).lower() in {"on", "in"} and bool(atom["truth"])
                for atom in atoms
            ) or any(bool(v) for v in (gt_row.get("grasp_truth") or {}).values())
            interval = positive_stride if positive else negative_stride
            if step % max(1, interval) != 0:
                continue
            image = cv2.imread(str(episode / row["images"]["agentview"]))
            if image is None:
                continue
            detections = segmenter.predict(image)
            tracks = tracker.update(detections)
            height, width = image.shape[:2]
            aperture = _aperture(row)
            eef_px = project_eef(camera, row)
            depth_map = None
            depth_rel = row.get("depth")
            if depth_rel:
                depth_image = cv2.imread(
                    str(episode / depth_rel), cv2.IMREAD_UNCHANGED
                )
                if depth_image is not None:
                    depth_map = depth_image.astype(np.float32) / float(
                        row.get("depth_scale", 65535.0)
                    )
            grasping = aperture is not None and aperture < 0.035

            for track in tracks:
                center = (
                    (track.box_xyxy[0] + track.box_xyxy[2]) / 2,
                    (track.box_xyxy[1] + track.box_xyxy[3]) / 2,
                )
                previous = centers.get(track.track_id)
                if previous is not None:
                    move = float(np.hypot(center[0] - previous[0], center[1] - previous[1]))
                    stable[track.track_id] = stable[track.track_id] + 1 if move <= 10 else 0
                centers[track.track_id] = center

            truth_pairs: dict[tuple[str, str, str], bool] = {}
            for atom in gt_row.get("atoms") or []:
                predicate = str(atom["atom"][0]).lower()
                if predicate in {"on", "in"} and len(atom["atom"]) >= 3:
                    obj = type_of(str(atom["atom"][1]), classes)
                    fixture = type_of(str(atom["atom"][2]), classes)
                    if obj and fixture:
                        truth_pairs[(predicate, obj, fixture)] = bool(atom["truth"])

            for predicate, obj_type, fix_type in targets:
                objects = [t for t in tracks if t.class_name == obj_type]
                fixtures = [d for d in detections if d.class_name == fix_type]
                if not objects or not fixtures:
                    continue
                obj = objects[0]
                fix = fixtures[0]
                label = truth_pairs.get((predicate, obj_type, fix_type))
                if label is None:
                    continue
                base_features = pair_features(
                    obj.box_xyxy,
                    fix.box_xyxy,
                    width=width,
                    height=height,
                    aperture=aperture,
                    eef_px=eef_px,
                    obj_conf=obj.conf,
                    fix_conf=fix.conf,
                    stable=stable[obj.track_id],
                    grasping=grasping,
                    is_in=predicate == "in",
                    depth_map=depth_map,
                    obj_mask=next(
                        (d.mask for d in detections if d.det_id == obj.det_id), None
                    ),
                    fix_mask=fix.mask,
                    camera=camera,
                )
                key = (predicate, obj_type, fix_type)
                if use_temporal:
                    features = base_features + temporal_features(list(history[key]))
                    history[key].append(base_features)
                else:
                    features = base_features
                rows.append(
                    {
                        "group": f"ep{episode_index}",
                        "predicate": predicate,
                        "label": int(label),
                        "features": features,
                    }
                )

            truth_grasp = any(bool(v) for v in (gt_row.get("grasp_truth") or {}).values())
            if tracks:
                nearest = min(
                    tracks,
                    key=lambda t: float(
                        np.hypot(
                            (t.box_xyxy[0] + t.box_xyxy[2]) / 2 - (eef_px[0] if eef_px else 0),
                            (t.box_xyxy[1] + t.box_xyxy[3]) / 2 - (eef_px[1] if eef_px else 0),
                        )
                    )
                    if eef_px
                    else 0.0,
                )
                features = grasp_features(
                    nearest.box_xyxy,
                    width=width,
                    height=height,
                    aperture=aperture,
                    eef_px=eef_px,
                    obj_conf=nearest.conf,
                    stable=stable[nearest.track_id],
                    grasping=grasping,
                    depth_map=depth_map,
                )
                rows.append(
                    {
                        "group": f"ep{episode_index}",
                        "predicate": "grasped",
                        "label": int(truth_grasp),
                        "features": features,
                    }
                )
            frames += 1
        print(f"[features] {summary.get('case_id')}: frames={frames}")
    return rows


def train(rows: list[dict], out: Path, *, use_temporal: bool) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    by_predicate: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_predicate[row["predicate"]].append(row)

    result = {}
    models = {}
    for predicate, items in by_predicate.items():
        names = (
            GRASP_FEATURES
            if predicate == "grasped"
            else (PAIR_FEATURES + TEMPORAL_FEATURES if use_temporal else PAIR_FEATURES)
        )
        X = np.asarray([item["features"] for item in items], dtype=float)
        y = np.asarray([item["label"] for item in items], dtype=int)
        groups = np.asarray([item["group"] for item in items])
        if len(set(y)) < 2:
            result[predicate] = {"samples": len(y), "note": "single class"}
            continue
        model = HistGradientBoostingClassifier(
            max_iter=200,
            learning_rate=0.08,
            max_depth=3,
            class_weight="balanced",
            random_state=0,
        )
        folds = GroupKFold(n_splits=min(5, len(set(groups))))
        tp = fp = fn = tn = 0
        cv_true: list[int] = []
        cv_prob: list[float] = []
        for train_idx, test_idx in folds.split(X, y, groups):
            fold_model = HistGradientBoostingClassifier(
                max_iter=200,
                learning_rate=0.08,
                max_depth=3,
                class_weight="balanced",
                random_state=0,
            )
            fold_model.fit(X[train_idx], y[train_idx])
            probability = fold_model.predict_proba(X[test_idx])[:, 1]
            cv_true.extend(int(v) for v in y[test_idx])
            cv_prob.extend(float(v) for v in probability)
            predicted = (probability >= 0.5).astype(int)
            tp += int(((predicted == 1) & (y[test_idx] == 1)).sum())
            fp += int(((predicted == 1) & (y[test_idx] == 0)).sum())
            fn += int(((predicted == 0) & (y[test_idx] == 1)).sum())
            tn += int(((predicted == 0) & (y[test_idx] == 0)).sum())
        best_threshold = 0.5
        best_f1 = -1.0
        best_counts = (tp, fp, fn, tn)
        for threshold in [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7]:
            t_tp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p >= threshold)
            t_fp = sum(1 for t, p in zip(cv_true, cv_prob) if t == 0 and p >= threshold)
            t_fn = sum(1 for t, p in zip(cv_true, cv_prob) if t == 1 and p < threshold)
            t_tn = sum(1 for t, p in zip(cv_true, cv_prob) if t == 0 and p < threshold)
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
                best_counts = (t_tp, t_fp, t_fn, t_tn)
        tp, fp, fn, tn = best_counts
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
            cv_metrics = {
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "f1": round(f1, 3),
                "threshold": best_threshold,
            }
        model.fit(X, y)
        models[predicate] = {
            "model": model,
            "features": names,
            "threshold": best_threshold,
            "temporal": use_temporal,
        }
        precision_all, recall_all, f1_all, _ = precision_recall_fscore_support(
            y, model.predict(X), average="binary", zero_division=0
        )
        result[predicate] = {
            "samples": len(y),
            "positives": int(y.sum()),
            "cv": {
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "f1": round(f1, 3),
                "threshold": best_threshold,
            },
            "train_fit": {
                "precision": round(float(precision_all), 3),
                "recall": round(float(recall_all), 3),
                "f1": round(float(f1_all), 3),
            },
        }
    joblib.dump(models, out / "model.joblib")
    (out / "metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (out / "features.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["group", "predicate", "label", *PAIR_FEATURES, *TEMPORAL_FEATURES, *GRASP_FEATURES]
        )
        for row in rows:
            writer.writerow([row["group"], row["predicate"], row["label"], *row["features"]])
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", default="configs/rtmdet_ins_tiny_libero27.py")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--device", default="0")
    parser.add_argument("--positive-stride", type=int, default=2)
    parser.add_argument("--negative-stride", type=int, default=10)
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--no-temporal", action="store_true")
    args = parser.parse_args()

    segmenter = RTMDetSegmenter(
        DetectorConfig(
            backend="rtmdet",
            device=args.device,
            config_path=args.config,
            weights=args.weights,
        )
    )
    rows = []
    for run in args.run:
        rows.extend(
            extract(
                run,
                segmenter,
                positive_stride=args.positive_stride,
                negative_stride=args.negative_stride,
                max_frames=args.max_frames,
                use_temporal=not args.no_temporal,
            )
        )
    result = train(rows, args.out, use_temporal=not args.no_temporal)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
