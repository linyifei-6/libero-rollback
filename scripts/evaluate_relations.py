"""Validate relation rules against simulator atoms / grasp truth.

Runs the fine-tuned detector on the raw agent-view frames of an episode run,
feeds detections through ByteTrack and the relation estimator, then compares
each frame's predictions with GT v3 ``atoms`` and ``grasp_truth``.

Usage::

    PYTHONPATH=experiments python scripts/evaluate_relations.py \
      --run runs/libero-40-masks-20261210 --out runs/relations-eval \
      --config configs/rtmdet_ins_tiny_libero27.py \
      --weights work_dirs/rtmdet_ins_tiny_libero27/epoch_12.pth --device 0
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
from edge_perception.detector import DetectorConfig, RTMDetSegmenter, Segmenter
from edge_perception.relations_v2 import RelationEstimator
from edge_perception.tracker import ByteTracker


def _predicates(truth_atoms: list[dict], grasp_truth: dict[str, bool]) -> dict[str, bool]:
    result = {}
    for atom in truth_atoms:
        name = str(atom["atom"][0]).lower()
        if name in {"on", "in", "open", "closed"}:
            result[name] = bool(atom["truth"])
    result["grasped"] = any(bool(v) for v in grasp_truth.values())
    return result


def evaluate_episode(
    episode: Path,
    segmenter,
    *,
    stride: int,
    max_frames: int,
    out: Path,
) -> dict:
    gt_rows = [
        json.loads(line)
        for line in (episode / "ground_truth.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    gt = {
        (row.get("phase"), row.get("step")): row
        for row in gt_rows
        if row.get("event") == "step"
    }
    obs_rows = [
        json.loads(line)
        for line in (episode / "observations.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    obs = [
        row
        for row in obs_rows
        if row.get("event") == "step" and row.get("images", {}).get("agentview")
    ]
    camera = None
    camera_path = episode / "camera.json"
    if camera_path.is_file():
        camera = json.loads(camera_path.read_text(encoding="utf-8"))["cameras"]["agentview"]

    class_names = [
        entry["name"]
        for entry in __import__("yaml").safe_load(
            Path("configs/libero-object-labels.yaml").read_text(encoding="utf-8")
        )["classes"]
    ]

    def type_of(instance: str) -> str | None:
        for name in class_names:
            if instance == name or instance.startswith(name + "_"):
                return name
        for name in class_names:
            if name in instance:
                return name
        return None

    summary = json.loads((episode / "summary.json").read_text(encoding="utf-8"))
    targets = []
    for atom in summary.get("goal_atoms") or []:
        predicate = str(atom[0]).lower()
        if predicate in {"on", "in"} and len(atom) >= 3:
            obj = type_of(str(atom[1]))
            fixture = type_of(str(atom[2]))
            if obj and fixture:
                targets.append(
                    {"predicate": predicate, "object": obj, "fixture": fixture}
                )

    tracker = ByteTracker(min_hits=1)
    estimator = RelationEstimator(camera, targets=targets)

    counts: dict[str, Counter] = {
        name: Counter() for name in ("on", "in", "open", "closed", "grasped")
    }
    frames = 0
    for row in obs[:: max(1, stride)]:
        if max_frames and frames >= max_frames:
            break
        image_path = episode / row["images"]["agentview"]
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        gt_row = gt.get((row.get("phase"), row.get("step")))
        if gt_row is None:
            continue
        detections = segmenter.predict(frame)
        tracks = tracker.update(detections)
        predictions, _ = estimator.update(detections, tracks, row)
        track_class = {track.track_id: track.class_name for track in tracks}

        truth_pairs: dict[str, set[tuple[str, str]]] = {"on": set(), "in": set()}
        truth_open = None
        for atom in gt_row.get("atoms") or []:
            name = str(atom["atom"][0]).lower()
            if name in truth_pairs:
                arguments = atom["atom"][1:]
                if len(arguments) >= 2 and atom["truth"]:
                    obj = type_of(str(arguments[0]))
                    fixture = type_of(str(arguments[1]))
                    if obj and fixture:
                        truth_pairs[name].add((obj, fixture))
            elif name == "open":
                truth_open = bool(atom["truth"])
        truth_grasp = any(bool(v) for v in (gt_row.get("grasp_truth") or {}).values())

        for name in ("on", "in"):
            predicted_pairs: set[tuple[str, str]] = set()
            prediction = predictions.get(name, {})
            if prediction.get("state") == "true":
                entity = (prediction.get("entities") or [None])[0]
                obj = track_class.get(entity)
                fixture = prediction.get("fixture")
                if obj and fixture:
                    predicted_pairs.add((obj, fixture))
            counter = counts[name]
            counter["tp"] += len(predicted_pairs & truth_pairs[name])
            counter["fp"] += len(predicted_pairs - truth_pairs[name])
            counter["fn"] += len(truth_pairs[name] - predicted_pairs)
            if not predicted_pairs and truth_pairs[name]:
                counter["unknown"] += 1

        if truth_open is not None:
            state = predictions.get("open", {}).get("state", "unknown")
            if state == "unknown":
                counts["open"]["unknown"] += 1
            elif (state == "true") == truth_open:
                counts["open"]["tp" if truth_open else "tn"] += 1
            else:
                counts["open"]["fp" if state == "true" else "fn"] += 1

        state = predictions.get("grasped", {}).get("state", "unknown")
        if state == "unknown":
            counts["grasped"]["unknown"] += 1
        elif (state == "true") == truth_grasp:
            counts["grasped"]["tp" if truth_grasp else "tn"] += 1
        else:
            counts["grasped"]["fp" if state == "true" else "fn"] += 1
        frames += 1

    result = {"episode": str(episode), "frames": frames, "predicates": {}}
    for name, counter in counts.items():
        tp, fp, fn = counter["tp"], counter["fp"], counter["fn"]
        unknown = counter["unknown"]
        evaluated = tp + fp + fn
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        result["predicates"][name] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": counter["tn"],
            "unknown": unknown,
            "evaluated": evaluated,
            "unknown_rate": (
                round(unknown / (evaluated + unknown), 3)
                if evaluated + unknown
                else None
            ),
            "precision": round(precision, 3) if precision is not None else None,
            "recall": round(recall, 3) if recall is not None else None,
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--backend", choices=("yolo", "rtmdet"), default="rtmdet")
    parser.add_argument("--config", default="configs/rtmdet_ins_tiny_libero27.py")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--device", default="0")
    parser.add_argument("--stride", type=int, default=5)
    parser.add_argument("--max-frames", type=int, default=80)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    detector_config = DetectorConfig(
        backend=args.backend,
        device=args.device,
        config_path=args.config,
        weights=args.weights,
    )
    segmenter = (
        RTMDetSegmenter(detector_config)
        if args.backend == "rtmdet"
        else Segmenter(detector_config)
    )
    episodes = sorted(args.run.glob("*/*/seed-*/summary.json"))
    results = []
    for summary_path in episodes:
        episode = summary_path.parent
        result = evaluate_episode(
            episode,
            segmenter,
            stride=args.stride,
            max_frames=args.max_frames,
            out=args.out,
        )
        results.append(result)
        print(f"[relations] {episode.name}: frames={result['frames']}")
        for name, metrics in result["predicates"].items():
            if metrics["evaluated"] or metrics["unknown"]:
                print(
                    f"  {name:8s} P={metrics['precision']} R={metrics['recall']} "
                    f"unknown_rate={metrics['unknown_rate']} n={metrics['evaluated']}"
                )
    (args.out / "relations.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
