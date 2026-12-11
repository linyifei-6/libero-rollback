"""Score the local detector against per-step simulator ground truth.

For every step that has both ``ground_truth.jsonl`` and raw observation frames:

* project simulator body centres into the agentview image using the camera
  parameters recorded in the ground-truth header;
* run the detector on the raw agentview frame;
* mark a body as *localised* when its projected centre falls inside a detection
  box that is not a degenerate full-scene box;
* report per-body coverage for the bodies that actually moved during the
  episode (likely the task-relevant objects) plus detector class counts.

This is a **localisation** score: it answers "does the detector put a box on the
task object at all", independent of the (COCO-only) class label.

Example::

    PYTHONPATH=<repo>/experiments python experiments/edge_perception/evaluate_gt.py \
        --run runs/l0-gt-20261209 --out runs/l0-gt-20261209/gt_eval --device 0
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

SKIP_PREFIXES = ("robot0_", "gripper0_", "mount0_", "world", "table", "floor")
DEGENERATE_BOX_FRACTION = 0.5
SUITE_DIRS = {
    "goal": "libero_goal",
    "object": "libero_object",
    "spatial": "libero_spatial",
    "l10": "libero_10",
}


def _parse_bddl_instances(path: Path) -> dict[str, str]:
    """Map BDDL instance names (e.g. ``moka_pot_1``) to their type (``moka_pot``)."""

    text = path.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    for key in ("objects", "fixtures"):
        match = re.search(r"\(:" + key + r"(.*?)\)\s*\(:", text, re.S)
        if not match:
            continue
        for line in match.group(1).splitlines():
            line = line.strip().strip("()")
            if "-" in line:
                instance, type_name = (part.strip() for part in line.split("-", 1))
                out[instance] = type_name.split()[0]
    return out


def _body_to_type(body_names: list[str], instances: dict[str, str]) -> dict[str, str]:
    """Map simulator body names to BDDL types via longest instance prefix."""

    mapping: dict[str, str] = {}
    ordered = sorted(instances, key=len, reverse=True)
    for body in body_names:
        for instance in ordered:
            if body == instance or body.startswith(instance + "_"):
                mapping[body] = instances[instance]
                break
    return mapping


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _world_to_pixel(camera: dict, points: np.ndarray) -> np.ndarray:
    """Project world points to (u, v) pixels; NaN for points behind the camera."""

    height = float(camera["height"])
    width = float(camera["width"])
    fovy = float(camera["fovy"])
    rotation = np.asarray(camera["mat"], dtype=np.float64).reshape(3, 3)
    position = np.asarray(camera["pos"], dtype=np.float64)

    pose = np.eye(4)
    pose[:3, :3] = rotation
    pose[:3, 3] = position
    pose = pose @ np.diag([1.0, -1.0, -1.0, 1.0])

    focal = 0.5 * height / np.tan(fovy * np.pi / 360.0)
    intrinsic = np.eye(4)
    intrinsic[0, 0] = focal
    intrinsic[1, 1] = focal
    intrinsic[0, 2] = width / 2.0
    intrinsic[1, 2] = height / 2.0
    transform = intrinsic @ np.linalg.inv(pose)

    homogeneous = np.concatenate([points, np.ones((len(points), 1))], axis=1)
    projected = (transform @ homogeneous.T).T
    depth = projected[:, 2:3]
    with np.errstate(divide="ignore", invalid="ignore"):
        uv = projected[:, :2] / depth
    uv[depth[:, 0] <= 1e-6] = np.nan
    return uv


def _box_contains(boxes: np.ndarray, u: float, v: float, width: int, height: int) -> bool:
    if not np.isfinite(u) or not np.isfinite(v):
        return False
    area_limit = DEGENERATE_BOX_FRACTION * width * height
    for x1, y1, x2, y2 in boxes:
        if (x2 - x1) * (y2 - y1) > area_limit:
            continue
        if x1 <= u <= x2 and y1 <= v <= y2:
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--weights", default="/home/ubuntu/whj/edge-dist/yolo11n-seg.pt")
    parser.add_argument("--backend", choices=("yolo", "rtmdet"), default="yolo")
    parser.add_argument("--rtmdet-config", default=None)
    parser.add_argument("--device", default="0")
    parser.add_argument(
        "--libero-home",
        default="/home/ubuntu/whj/work/assets/LIBERO",
        help="LIBERO checkout root (contains libero/libero/bddl_files)",
    )
    parser.add_argument(
        "--labels",
        default=str(
            Path(__file__).resolve().parents[2] / "configs" / "libero-object-labels.yaml"
        ),
        help="label taxonomy YAML (LIBERO 40-task classes)",
    )
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--moving", type=int, default=8, help="report this many most-moving bodies")
    args = parser.parse_args()

    import cv2

    from edge_perception.detector import DetectorConfig, RTMDetSegmenter, Segmenter

    if args.backend == "rtmdet":
        weights = args.weights
        if weights == "/home/ubuntu/whj/edge-dist/yolo11n-seg.pt":
            weights = "/home/ubuntu/whj/edge-dist/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.pth"
        segmenter = RTMDetSegmenter(
            DetectorConfig(
                weights=weights,
                device=args.device,
                conf=args.conf,
                backend="rtmdet",
                config_path=args.rtmdet_config,
            )
        )
    else:
        segmenter = Segmenter(
            DetectorConfig(
                weights=args.weights,
                device=args.device,
                imgsz=args.imgsz,
                conf=args.conf,
            )
        )

    import yaml

    labels_path = Path(args.labels)
    label_kind: dict[str, str] = {}
    background_only: set[str] = set()
    if labels_path.is_file():
        label_cfg = yaml.safe_load(labels_path.read_text(encoding="utf-8")) or {}
        label_kind = {
            str(entry["name"]): str(entry.get("kind", "object"))
            for entry in label_cfg.get("classes", [])
        }
        background_only = {str(name) for name in label_cfg.get("background_only", [])}

    episodes = sorted(args.run.glob("*/*/seed-*/summary.json"))
    if not episodes:
        raise SystemExit(f"no episodes under {args.run}")

    results: list[dict] = []
    for summary_path in episodes:
        case_dir = summary_path.parent
        gt_path = case_dir / "ground_truth.jsonl"
        obs_path = case_dir / "observations.jsonl"
        if not gt_path.is_file() or not obs_path.is_file():
            continue

        gt_rows = _load_jsonl(gt_path)
        header = gt_rows[0]
        gt_steps = [row for row in gt_rows if row.get("event") == "step"]
        obs_rows = _load_jsonl(obs_path)
        obs_steps = [row for row in obs_rows if row.get("event") == "step"]
        images = {
            (row.get("phase"), row.get("step")): row.get("images")
            for row in obs_steps
        }
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        gt_bodies = [str(name) for name in header["body_names"]]
        target_names: set[str] = set()
        for name in summary.get("revoked_objects") or []:
            target_names.update(
                body for body in gt_bodies if body == name or body.startswith(f"{name}_")
            )
        for atom in summary.get("goal_atoms") or []:
            for token in atom:
                token = str(token)
                target_names.update(
                    body for body in gt_bodies if body == token or body.startswith(f"{token}_")
                )

        width = int(header["image"]["width"])
        height = int(header["image"]["height"])
        camera = header["cameras"]["agentview"]
        body_names = [str(name) for name in header["body_names"]]

        instances: dict[str, str] = {}
        bddl_name = summary.get("bddl_name")
        suite = summary.get("suite")
        if bddl_name and suite in SUITE_DIRS:
            bddl_path = (
                Path(args.libero_home)
                / "libero"
                / "libero"
                / "bddl_files"
                / SUITE_DIRS[suite]
                / f"{bddl_name}.bddl"
            )
            if bddl_path.is_file():
                instances = _parse_bddl_instances(bddl_path)
        body_to_type = _body_to_type(body_names, instances)
        target_classes = sorted(
            {body_to_type[body] for body in target_names if body in body_to_type}
        )

        track: dict[str, list[list[float]]] = {name: [] for name in body_names}
        covered: Counter[str] = Counter()
        seen: Counter[str] = Counter()
        class_seen: Counter[str] = Counter()
        class_covered: Counter[str] = Counter()
        class_counts: Counter[str] = Counter()
        detections_total = 0
        frames = 0

        for gt_row in gt_steps:
            phase = gt_row.get("phase")
            phase_images = images.get((phase, gt_row.get("step")))
            if not phase_images or "agentview" not in phase_images:
                continue
            image_path = case_dir / phase_images["agentview"]
            frame = cv2.imread(str(image_path))
            if frame is None:
                continue
            objects = gt_row.get("objects", {})
            names = [name for name in objects if name in track]
            if not names:
                continue
            points = np.asarray([objects[name] for name in names], dtype=np.float64)
            uv = _world_to_pixel(camera, points)

            detections = segmenter.predict(frame)
            detections_total += len(detections)
            class_counts.update(det.class_name for det in detections)
            frames += 1
            if detections:
                boxes = np.asarray(
                    [det.box_xyxy for det in detections], dtype=np.float64
                )
            else:
                boxes = np.zeros((0, 4))

            step_flags: dict[str, list[bool]] = {}
            for name, (u, v) in zip(names, uv, strict=True):
                track[name].append(objects[name])
                seen[name] += 1
                localised = _box_contains(boxes, float(u), float(v), width, height)
                if localised:
                    covered[name] += 1
                type_name = body_to_type.get(name)
                if type_name:
                    step_flags.setdefault(type_name, []).append(localised)
            for type_name, flags in step_flags.items():
                class_seen[type_name] += 1
                if any(flags):
                    class_covered[type_name] += 1

        moving: list[tuple[str, float]] = []
        for name, positions in track.items():
            if not positions or any(name.startswith(prefix) for prefix in SKIP_PREFIXES):
                continue
            array = np.asarray(positions, dtype=np.float64)
            moving.append((name, float(np.linalg.norm(array.std(axis=0)))))
        moving.sort(key=lambda item: item[1], reverse=True)
        top = moving[: args.moving]

        results.append(
            {
                "case_id": json.loads(summary_path.read_text(encoding="utf-8")).get("case_id"),
                "frames": frames,
                "det_per_frame": round(detections_total / max(1, frames), 3),
                "class_counts": dict(class_counts.most_common(10)),
                "moving_objects": [
                    {
                        "name": name,
                        "movement": round(score, 4),
                        "frames": seen.get(name, 0),
                        "localised": covered.get(name, 0),
                        "coverage": round(covered.get(name, 0) / max(1, seen.get(name, 0)), 4),
                    }
                    for name, score in top
                ],
                "targets": [
                    {
                        "name": name,
                        "frames": seen.get(name, 0),
                        "localised": covered.get(name, 0),
                        "coverage": round(covered.get(name, 0) / max(1, seen.get(name, 0)), 4),
                    }
                    for name in sorted(target_names)
                    if name in seen
                ],
                "target_classes": target_classes,
                "classes": [
                    {
                        "name": type_name,
                        "kind": label_kind.get(type_name, "object"),
                        "steps": class_seen[type_name],
                        "covered": class_covered[type_name],
                        "coverage": round(
                            class_covered[type_name] / max(1, class_seen[type_name]), 4
                        ),
                    }
                    for type_name in sorted(
                        class_seen, key=lambda name: -class_seen[name]
                    )
                    if type_name not in background_only
                ],
            }
        )
        print(f"{results[-1]['case_id']}: frames={frames} det/frame={results[-1]['det_per_frame']}")

    payload = {
        "run": str(args.run),
        "backend": args.backend,
        "weights": str(segmenter.config.weights),
        "labels": str(args.labels),
        "score_threshold": args.conf,
        "results": results,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "gt_eval.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# 本地检测模型 vs 仿真真值（定位覆盖）",
        "",
        f"- run: `{args.run}`",
        f"- backend: `{args.backend}` weights: `{segmenter.config.weights}`",
        f"- conf={args.conf}",
        "- 指标：任务相关（移动最多）物体中心是否落在检测框内；"
        "面积 >50% 画面的退化框不计",
        "",
    ]
    for result in results:
        lines += [
            f"## {result['case_id']}",
            "",
            f"frames={result['frames']}，det/frame={result['det_per_frame']}，"
            f"类别={result['class_counts']}",
            "",
            "| body | movement | frames | localised | coverage |",
            "|---|---:|---:|---:|---:|",
        ]
        for row in result["moving_objects"]:
            lines.append(
                f"| {row['name']} | {row['movement']:.3f} | {row['frames']} | "
                f"{row['localised']} | {row['coverage']:.0%} |"
            )
        lines += [
            "",
            "| target body | frames | localised | coverage |",
            "|---|---:|---:|---:|",
        ]
        for row in result["targets"]:
            lines.append(
                f"| {row['name']} | {row['frames']} | {row['localised']} | "
                f"{row['coverage']:.0%} |"
            )
        lines += [
            "",
            "### 按类别（40-task 标签集）",
            "",
            "| class | kind | steps | covered | coverage |",
            "|---|---|---:|---:|---:|",
        ]
        for row in result["classes"]:
            lines.append(
                f"| {row['name']} | {row['kind']} | {row['steps']} | "
                f"{row['covered']} | {row['coverage']:.0%} |"
            )
        lines += ["", f"任务 target classes：{', '.join(result['target_classes']) or '-'}", ""]
    (args.out / "gt_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[gt-eval] out -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
