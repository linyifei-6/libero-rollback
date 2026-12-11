"""Predict BDDL goal-atom truth from RGB + depth and compare with simulator GT.

This is the offline bridge to the recovery framework: for each sampled frame we
run the detector, tracker, learned relation model and ``PerceptionGoalTruth``,
then score predicted atoms against GT v3 ``atoms``.

Usage::

    PYTHONPATH=experiments python scripts/predict_goal_truth.py \
      --episode runs/libero-40-depth-20261210/spatial/b-spatial-t000-g-l0/seed-0 \
      --model runs/relation-model-depth-150t-20261210/model.joblib \
      --config configs/rtmdet_ins_tiny_libero27.py \
      --weights work_dirs/rtmdet_ins_tiny_libero27/epoch_12.pth --device 0
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import yaml
from edge_perception.detector import DetectorConfig, RTMDetSegmenter
from edge_perception.goal_truth import PerceptionGoalTruth
from edge_perception.open_state import OpenStateClassifier
from edge_perception.relation_features import type_of
from edge_perception.relation_model import LearnedRelationModel
from edge_perception.tracker import ByteTracker


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def run_episode(
    episode: Path,
    segmenter,
    relation_model,
    open_classifier,
    turnon_classifier,
    *,
    stride: int,
    open_diff_threshold: float,
    camera_classifier=None,
) -> dict:
    summary = json.loads((episode / "summary.json").read_text(encoding="utf-8"))
    camera = json.loads((episode / "camera.json").read_text(encoding="utf-8"))["cameras"][
        "agentview"
    ]
    classes = [
        entry["name"]
        for entry in yaml.safe_load(
            Path("configs/libero-object-labels.yaml").read_text(encoding="utf-8")
        )["classes"]
    ]
    targets = []
    for atom in summary.get("goal_atoms") or []:
        predicate = str(atom[0]).lower()
        if predicate in {"on", "in"}:
            targets.append(
                {
                    "predicate": predicate,
                    "object": type_of(str(atom[1]), classes),
                    "fixture": type_of(str(atom[2]), classes),
                }
            )
    mapper = PerceptionGoalTruth(summary.get("goal_atoms") or [], classes)
    open_level = None
    open_predicate = None
    open_target = None
    open_model_key = None
    for atom in summary.get("goal_atoms") or []:
        if str(atom[0]).lower() in {"open", "close"} and len(atom) >= 2:
            open_predicate = str(atom[0]).lower()
            argument = str(atom[1])
            open_target = type_of(argument, classes)
            open_model_key = argument.removesuffix("_region").replace("_cabinet_", "_")
            for prefix in ("wooden_cabinet_1", "white_cabinet_1"):
                if argument.startswith(prefix):
                    suffix = argument[len(prefix):].strip("_").replace("_region", "")
                    if suffix in {"top", "middle", "bottom"}:
                        open_level = suffix
    observations = [
        row
        for row in _read_jsonl(episode / "observations.jsonl")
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
    counts: Counter[str] = Counter()
    references: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    self_confirm: dict[str, int] = {}
    rows_out: list[dict] = []
    frames = 0
    for row in observations[:: max(1, stride)]:
        gt_row = gt.get((row.get("phase"), row.get("step")))
        if gt_row is None:
            continue
        image = cv2.imread(str(episode / row["images"]["agentview"]))
        if image is None:
            continue
        detections = segmenter.predict(image)
        tracks = tracker.update(detections)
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
        aperture = row.get("robot0_gripper_qpos")
        aperture = (
            float(np.abs(np.asarray(aperture, dtype=float)).sum())
            if aperture is not None
            else None
        )
        depth_map = None
        depth_rel = row.get("depth")
        if depth_rel:
            depth_image = cv2.imread(str(episode / depth_rel), cv2.IMREAD_UNCHANGED)
            if depth_image is not None:
                depth_map = depth_image.astype(np.float32) / float(
                        row.get("depth_scale", 65535.0)
                    )
        predictions = relation_model.predict(
            detections,
            tracks,
            row,
            targets,
            width=image.shape[1],
            height=image.shape[0],
            depth_map=depth_map,
            camera=camera,
            aperture=aperture,
            stable_by_track=stable,
            grasping=aperture is not None and aperture < 0.035,
        )
        if open_predicate is not None:
            fixtures = [
                det
                for det in detections
                if det.class_name == open_target
            ]
            if fixtures:
                fixture = max(fixtures, key=lambda det: det.conf)
                box = list(fixture.box_xyxy)
                if open_level and fixture.class_name in {"wooden_cabinet", "white_cabinet"}:
                    x1, y1, x2, y2 = box
                    height_px = y2 - y1
                    if open_level == "top":
                        box = [x1, y1, x2, y1 + height_px / 3]
                    elif open_level == "middle":
                        box = [x1, y1 + height_px / 3, x2, y1 + 2 * height_px / 3]
                    else:
                        box = [x1, y1 + 2 * height_px / 3, x2, y2]
                x1, y1, x2, y2 = [int(v) for v in box]
                patch = image[
                    max(0, y1) : min(image.shape[0], y2),
                    max(0, x1) : min(image.shape[1], x2),
                ]
                use_model = (patch.size and open_classifier is not None
                             and open_classifier.supports(open_model_key))
                if use_model:
                    probability = open_classifier.predict(image, box, open_model_key)
                    opened = probability >= open_classifier.threshold_for(open_model_key)
                    for label, value, confidence in (("open", opened, probability),
                                                      ("closed", not opened, 1.0 - probability)):
                        predictions[label] = {
                            "state": "true" if value else "false",
                            "confidence": confidence, "reason": "fixture_crop_classifier",
                            "fixture": fixture.class_name,
                        }
                elif patch.size:
                    gray = cv2.resize(
                        cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), (48, 48)
                    ).astype(np.float32) / 255.0
                    color = cv2.resize(patch, (48, 48))
                    hsv = cv2.cvtColor(color, cv2.COLOR_BGR2HSV)
                    robot_like = (hsv[..., 1] < 45) & (hsv[..., 2] > 175)
                    fixture_mask = ~robot_like
                    key = f"{fixture.class_name}:{open_level}"
                    reference = references.get(key)
                    if reference is None:
                        references[key] = (gray, fixture_mask)
                        difference = 0.0
                    else:
                        ref_gray, ref_mask = reference
                        mask = ref_mask & fixture_mask
                        if mask.sum() < 50:
                            difference = 0.0
                        else:
                            difference = float(
                                ((np.abs(gray - ref_gray) > 0.12) & mask).sum()
                                / mask.sum()
                            )
                    if difference >= open_diff_threshold:
                        self_confirm[key] = self_confirm.get(key, 0) + 1
                    else:
                        self_confirm[key] = 0
                    changed = self_confirm.get(key, 0) >= 3
                    if open_predicate == "open":
                        predictions["open"] = {
                            "state": "true" if changed else "false",
                            "confidence": min(1.0, difference / max(1e-6, open_diff_threshold)),
                            "reason": "initial_frame_difference",
                            "fixture": fixture.class_name,
                        }
                        predictions["closed"] = {
                            "state": "false" if changed else "true",
                            "confidence": min(1.0, difference / max(1e-6, open_diff_threshold)),
                            "reason": "initial_frame_difference",
                            "fixture": fixture.class_name,
                        }
                    else:
                        predictions["closed"] = {
                            "state": "true" if changed else "false",
                            "confidence": min(1.0, difference / max(1e-6, open_diff_threshold)),
                            "reason": "initial_frame_difference",
                            "fixture": fixture.class_name,
                        }
                        predictions["open"] = {
                            "state": "false" if changed else "true",
                            "confidence": min(1.0, difference / max(1e-6, open_diff_threshold)),
                            "reason": "initial_frame_difference",
                            "fixture": fixture.class_name,
                        }
        if turnon_classifier is not None:
            stoves = [det for det in detections if det.class_name == "flat_stove"]
            if stoves:
                stove = max(stoves, key=lambda det: det.conf)
                x1, y1, x2, y2 = stove.box_xyxy
                width_px, height_px = x2 - x1, y2 - y1
                subbox = [x1, y1, x1 + 0.55 * width_px, y1 + 0.45 * height_px]
                probability = turnon_classifier.predict(image, subbox)
                threshold = turnon_classifier.threshold
                predictions["turnon"] = {
                    "state": "true" if probability >= threshold else "false",
                    "confidence": probability,
                    "reason": "scripted_turnon_classifier",
                    "fixture": stove.class_name,
                }
        predicted = mapper.map(predictions)
        if camera_classifier is not None:
            for index, item in enumerate(predicted):
                visual = camera_classifier.predict(image, item["atom"])
                if visual is not None:
                    predicted[index] = visual
        rows_out.append(
            {
                "phase": row.get("phase"),
                "step": int(row.get("step", 0)),
                "atoms": predicted,
            }
        )
        truth_atoms = {
            tuple(atom["atom"]): bool(atom["truth"])
            for atom in (gt_row.get("atoms") or [])
        }
        for item in predicted:
            if not item["supported"]:
                continue
            key = tuple(item["atom"])
            if key not in truth_atoms:
                continue
            expected = truth_atoms[key]
            got = bool(item["truth"])
            if expected and got:
                counts[f"{str(item['atom'][0]).lower()}:tp"] += 1
            elif expected and not got:
                counts[f"{str(item['atom'][0]).lower()}:fn"] += 1
            elif not expected and got:
                counts[f"{str(item['atom'][0]).lower()}:fp"] += 1
            else:
                counts[f"{str(item['atom'][0]).lower()}:tn"] += 1
        frames += 1

    result = {
        "episode": str(episode),
        "frames": frames,
        "per_predicate": {},
        "rows": rows_out,
    }
    for predicate in ("on", "in", "open", "close", "turnon"):
        tp, fp, fn, tn = (counts[f"{predicate}:{k}"] for k in ("tp", "fp", "fn", "tn"))
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        result["per_predicate"][predicate] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "precision": round(precision, 3) if precision is not None else None,
            "recall": round(recall, 3) if recall is not None else None,
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--config", default="configs/rtmdet_ins_tiny_libero27.py")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--device", default="0")
    parser.add_argument("--stride", type=int, default=10)
    parser.add_argument("--open-classifier", default=None)
    parser.add_argument("--camera-atoms", type=Path, help="Fixed-camera RGB goal-atom checkpoint")
    parser.add_argument("--turnon-classifier", default=None)
    parser.add_argument("--open-diff-threshold", type=float, default=0.15)
    parser.add_argument("--conf", type=float, default=0.1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    segmenter = RTMDetSegmenter(
        DetectorConfig(
            backend="rtmdet",
            device=args.device,
            conf=args.conf,
            config_path=args.config,
            weights=args.weights,
        )
    )
    relation_model = LearnedRelationModel(args.model)
    open_classifier = (
        OpenStateClassifier(args.open_classifier) if args.open_classifier else None
    )
    turnon_classifier = (
        OpenStateClassifier(args.turnon_classifier) if args.turnon_classifier else None
    )
    camera_classifier = None
    if args.camera_atoms:
        from edge_perception.camera_atoms import CameraAtomClassifier
        camera_classifier = CameraAtomClassifier(args.camera_atoms)
    result = run_episode(
        args.episode,
        segmenter,
        relation_model,
        open_classifier,
        turnon_classifier,
        stride=args.stride,
        open_diff_threshold=args.open_diff_threshold,
        camera_classifier=camera_classifier,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
