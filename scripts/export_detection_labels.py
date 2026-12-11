"""Export detection/segmentation supervision labels from simulator ground truth.

Reads episodes that have ``ground_truth.jsonl`` (schema v2, with per-body boxes),
``observations.jsonl`` (raw agentview frame paths) and ``summary.json``.
Each simulator body is mapped to a LIBERO 40-task class through the task BDDL
(``instance - type``); background-only types are dropped.

Output layout (YOLO format by default)::

    <out>/
    ├── images/{train,val}/*.jpg
    ├── labels/{train,val}/*.txt      # class cx cy w h (normalized)
    ├── dataset.yaml                  # ultralytics-style data file
    └── stats.json / stats.md

Splits are **by task** (all frames of a task go to one side), matching the plan's
"do not split adjacent frames across sets" rule.

Example::

    python scripts/export_detection_labels.py \
        --run runs/l0-labels-20261209 --out datasets/libero-l0-labels --stride 10
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import yaml

SUITE_DIRS = {
    "goal": "libero_goal",
    "object": "libero_object",
    "spatial": "libero_spatial",
    "l10": "libero_10",
}


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _parse_bddl_instances(path: Path) -> dict[str, str]:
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
    mapping: dict[str, str] = {}
    ordered = sorted(instances, key=len, reverse=True)
    for body in body_names:
        for instance in ordered:
            if body == instance or body.startswith(instance + "_"):
                mapping[body] = instances[instance]
                break
    return mapping


def _body_to_instance(body_names: list[str], instances: dict[str, str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    ordered = sorted(instances, key=len, reverse=True)
    for body in body_names:
        for instance in ordered:
            if body == instance or body.startswith(instance + "_"):
                mapping[body] = instance
                break
    return mapping


def _scan_task_classes(
    episodes: list[Path], class_names: set[str], libero_home: str
) -> dict[tuple[str, str], Counter[str]]:
    """Count, per task, how many sampled GT frames contain each class."""

    counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for summary_path in episodes:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        suite = summary.get("suite")
        bddl_name = summary.get("bddl_name")
        if not suite or not bddl_name or suite not in SUITE_DIRS:
            continue
        gt_path = summary_path.parent / "ground_truth.jsonl"
        if not gt_path.is_file():
            continue
        bddl_path = (
            Path(libero_home)
            / "libero"
            / "libero"
            / "bddl_files"
            / SUITE_DIRS[suite]
            / f"{bddl_name}.bddl"
        )
        if not bddl_path.is_file():
            continue
        instances = _parse_bddl_instances(bddl_path)
        rows = _load_jsonl(gt_path)
        body_to_instance = _body_to_instance(
            [str(name) for name in rows[0]["body_names"]], instances
        )
        key = (suite, bddl_name)
        for row in rows:
            if row.get("event") != "step" or not row.get("boxes"):
                continue
            present: set[str] = set()
            for body in row["boxes"]:
                instance = body_to_instance.get(body)
                if instance is None:
                    continue
                type_name = instances.get(instance)
                if type_name in class_names:
                    present.add(type_name)
            for type_name in present:
                counts[key][type_name] += 1
    return counts


def _select_coverage_split(
    counts: dict[tuple[str, str], Counter[str]],
    class_names: list[str],
    *,
    max_tasks: int = 12,
) -> tuple[list[tuple[str, str]], dict[str, int], Counter[str], dict[str, int]]:
    """Pick val tasks so every class reaches a minimum number of val frames."""

    totals = {
        name: sum(task_counts[name] for task_counts in counts.values())
        for name in class_names
    }
    targets = {}
    for name in class_names:
        total = totals[name]
        if total == 0:
            targets[name] = 0
        else:
            targets[name] = min(total, max(5, min(30, int(0.1 * total))))

    covered: Counter[str] = Counter()
    selected: list[tuple[str, str]] = []
    suites = sorted({suite for suite, _ in counts})

    # One seed task per suite, chosen to reduce the largest class deficits.
    for suite in suites:
        candidates = sorted(key for key in counts if key[0] == suite)
        if not candidates:
            continue

        def gain(task: tuple[str, str]) -> int:
            return sum(
                min(counts[task][name], targets[name] - covered[name])
                for name in class_names
            )

        best = max(candidates, key=gain)
        selected.append(best)
        covered.update(counts[best])

    while len(selected) < max_tasks:
        deficits = [name for name in class_names if covered[name] < targets[name]]
        if not deficits:
            break
        candidates = sorted(key for key in counts if key not in selected)
        if not candidates:
            break

        def gain(task: tuple[str, str]) -> int:
            return sum(
                min(counts[task][name], targets[name] - covered[name])
                for name in deficits
            )

        best = max(candidates, key=gain)
        if gain(best) <= 0:
            break
        selected.append(best)
        covered.update(counts[best])

    return selected, targets, covered, totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--labels",
        default=str(
            Path(__file__).resolve().parents[1] / "configs" / "libero-object-labels.yaml"
        ),
    )
    parser.add_argument("--libero-home", default="/home/ubuntu/whj/work/assets/LIBERO")
    parser.add_argument("--stride", type=int, default=10, help="keep every Nth GT step")
    parser.add_argument("--max-per-case", type=int, default=0, help="cap frames per episode")
    parser.add_argument("--val-every", type=int, default=5, help="every Nth task goes to val")
    parser.add_argument(
        "--val-mode",
        choices=("every", "coverage"),
        default="coverage",
        help="coverage: choose val tasks so all 27 classes appear in val",
    )
    parser.add_argument("--split-file", type=Path, default=None, help="reuse a frozen split.json")
    parser.add_argument("--split-out", type=Path, default=None, help="where to write split.json")
    parser.add_argument(
        "--masks",
        action="store_true",
        help="require GT v3 mask_file and merge masks per instance",
    )
    parser.add_argument(
        "--coco",
        action="store_true",
        help="write annotations/instances_{train,val}.json (with segmentation when --masks)",
    )
    args = parser.parse_args()

    import cv2

    label_cfg = yaml.safe_load(Path(args.labels).read_text(encoding="utf-8"))
    classes = label_cfg["classes"]
    class_id = {entry["name"]: int(entry["id"]) for entry in classes}
    class_kind = {entry["name"]: entry.get("kind", "object") for entry in classes}
    background = {str(name) for name in label_cfg.get("background_only", [])}

    episodes: list[Path] = []
    for run_root in args.run:
        episodes.extend(run_root.glob("*/*/seed-*/summary.json"))
    episodes = sorted(set(episodes))
    if not episodes:
        raise SystemExit(f"no episodes under {args.run}")

    # Split by complete task (suite, bddl_name), never by frame or case variant.
    task_keys: set[tuple[str, str]] = set()
    for summary_path in episodes:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        suite = summary.get("suite")
        bddl_name = summary.get("bddl_name")
        if suite and bddl_name:
            task_keys.add((suite, bddl_name))
    ordered_tasks = sorted(task_keys)
    out = args.out
    split_path = args.split_file or (args.split_out or (out / "split.json"))
    class_names = [entry["name"] for entry in classes]
    split_payload = None
    if args.split_file is not None:
        if not split_path.is_file():
            raise SystemExit(f"split file not found: {split_path}")
        split_payload = json.loads(split_path.read_text(encoding="utf-8"))
        val_tasks = {tuple(item) for item in split_payload["val_tasks"]}
    elif args.val_mode == "coverage":
        counts = _scan_task_classes(episodes, set(class_names), args.libero_home)
        selected, targets, covered, totals = _select_coverage_split(counts, class_names)
        val_tasks = set(selected)
        split_payload = {
            "version": 1,
            "mode": "coverage",
            "val_tasks": [[suite, bddl] for suite, bddl in selected],
            "targets": targets,
            "val_counts": dict(covered),
            "totals": totals,
            "classes_covered": [name for name in class_names if covered[name] > 0],
        }
        split_path.parent.mkdir(parents=True, exist_ok=True)
        split_path.write_text(
            json.dumps(split_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(
            f"[labels] coverage split: val_tasks={len(selected)} "
            f"classes={len(split_payload['classes_covered'])}/{len(class_names)}"
        )
    else:
        val_tasks = {
            key
            for index, key in enumerate(ordered_tasks)
            if index % max(1, args.val_every) == args.val_every - 1
        }

    for subset in ("train", "val"):
        (out / "images" / subset).mkdir(parents=True, exist_ok=True)
        (out / "labels" / subset).mkdir(parents=True, exist_ok=True)

    coco_payload = {
        subset: {
            "images": [],
            "annotations": [],
            "categories": [
                {"id": int(entry["id"]) + 1, "name": entry["name"]} for entry in classes
            ],
        }
        for subset in ("train", "val")
    }
    coco_image_id = 1
    coco_ann_id = 1

    stats: dict = {
        "run": [str(run) for run in args.run],
        "classes": classes,
        "tasks": [],
        "images": 0,
        "boxes": 0,
    }
    per_class: Counter[str] = Counter()

    for summary_path in episodes:
        case_dir = summary_path.parent
        gt_path = case_dir / "ground_truth.jsonl"
        obs_path = case_dir / "observations.jsonl"
        if not gt_path.is_file() or not obs_path.is_file():
            continue
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        header = _load_jsonl(gt_path)[0]
        if "boxes" not in next(
            (row for row in _load_jsonl(gt_path) if row.get("event") == "step"), {}
        ):
            print(f"[labels] skip {case_dir}: ground_truth has no boxes (v1)")
            continue

        bddl_name = summary.get("bddl_name")
        suite = summary.get("suite")
        instances: dict[str, str] = {}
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
        body_to_instance = _body_to_instance(
            [str(n) for n in header["body_names"]], instances
        )
        body_id_by_name = {
            str(name): index for index, name in enumerate(header["body_names"])
        }

        subset = "val" if (suite, bddl_name) in val_tasks else "train"
        task_id = summary.get("case_id")
        task_stats = {"case_id": task_id, "suite": suite, "subset": subset, "images": 0, "boxes": 0}

        images = {
            (row.get("phase"), row.get("step")): row.get("images")
            for row in _load_jsonl(obs_path)
            if row.get("event") == "step"
        }
        kept = 0
        for row in _load_jsonl(gt_path):
            if row.get("event") != "step" or not row.get("boxes"):
                continue
            if row["step"] % max(1, args.stride) != 0:
                continue
            if args.max_per_case and kept >= args.max_per_case:
                break
            phase_images = images.get((row.get("phase"), row.get("step")))
            if not phase_images or "agentview" not in phase_images:
                continue
            source = case_dir / phase_images["agentview"]
            frame = cv2.imread(str(source))
            if frame is None:
                continue
            height, width = frame.shape[:2]
            mask_img = None
            if args.masks or args.coco:
                mask_rel = row.get("mask_file")
                if mask_rel:
                    mask_img = cv2.imread(
                        str(case_dir / mask_rel), cv2.IMREAD_UNCHANGED
                    )
                if args.masks and mask_img is None:
                    continue
            image_id = None
            if args.coco:
                image_id = coco_image_id
                coco_image_id += 1
            lines: list[str] = []
            # Merge all body boxes of one object instance (a cabinet has several
            # drawer bodies, a stove several parts), then emit one box per instance.
            instance_boxes: dict[str, list[float]] = {}
            instance_type: dict[str, str] = {}
            instance_body_ids: dict[str, list[int]] = {}
            for body, box in row["boxes"].items():
                instance = body_to_instance.get(body)
                if instance is None:
                    continue
                type_name = instances.get(instance)
                if type_name not in class_id or type_name in background:
                    continue
                instance_body_ids.setdefault(instance, []).append(
                    body_id_by_name.get(body, -1)
                )
                x1, y1, x2, y2 = [float(v) for v in box]
                x1, x2 = max(0.0, min(width - 1, x1)), max(0.0, min(width - 1, x2))
                y1, y2 = max(0.0, min(height - 1, y1)), max(0.0, min(height - 1, y2))
                if x2 - x1 < 2 or y2 - y1 < 2:
                    continue
                current = instance_boxes.get(instance)
                if current is None:
                    instance_boxes[instance] = [x1, y1, x2, y2]
                    instance_type[instance] = type_name
                else:
                    current[0] = min(current[0], x1)
                    current[1] = min(current[1], y1)
                    current[2] = max(current[2], x2)
                    current[3] = max(current[3], y2)
            for instance, (x1, y1, x2, y2) in instance_boxes.items():
                type_name = instance_type[instance]
                seg = None
                if mask_img is not None:
                    mask = np.zeros(mask_img.shape, dtype=bool)
                    for body_id in instance_body_ids.get(instance, []):
                        if body_id >= 0:
                            mask |= mask_img == body_id
                    if mask.any():
                        ys, xs = np.nonzero(mask)
                        x1, y1 = float(xs.min()), float(ys.min())
                        x2, y2 = float(xs.max() + 1), float(ys.max() + 1)
                        contours, _ = cv2.findContours(
                            mask.astype(np.uint8),
                            cv2.RETR_EXTERNAL,
                            cv2.CHAIN_APPROX_SIMPLE,
                        )
                        polygons = []
                        for contour in contours:
                            if len(contour) < 3 or cv2.contourArea(contour) < 4:
                                continue
                            polygon = contour.reshape(-1).astype(float).tolist()
                            if len(polygon) >= 6:
                                polygons.append(polygon)
                        if polygons:
                            seg = polygons
                if args.masks and seg is None:
                    continue
                cx = ((x1 + x2) / 2) / width
                cy = ((y1 + y2) / 2) / height
                bw = (x2 - x1) / width
                bh = (y2 - y1) / height
                lines.append(f"{class_id[type_name]} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
                per_class[type_name] += 1
                if args.coco:
                    annotation = {
                        "id": coco_ann_id,
                        "image_id": image_id,
                        "category_id": class_id[type_name] + 1,
                        "bbox": [round(x1, 2), round(y1, 2), round(x2 - x1, 2), round(y2 - y1, 2)],
                        "area": round((x2 - x1) * (y2 - y1), 2),
                        "iscrowd": 0,
                    }
                    if seg is not None:
                        annotation["segmentation"] = seg
                    coco_payload[subset]["annotations"].append(annotation)
                    coco_ann_id += 1
            if not lines:
                continue
            stem = (
                f"{task_id}-s{int(summary.get('seed', 0))}-"
                f"{row.get('phase', 'step')}-{row['step']:06d}"
            )
            shutil.copy(source, out / "images" / subset / f"{stem}.jpg")
            (out / "labels" / subset / f"{stem}.txt").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )
            if args.coco:
                coco_payload[subset]["images"].append(
                    {
                        "id": image_id,
                        "file_name": f"{stem}.jpg",
                        "width": int(width),
                        "height": int(height),
                    }
                )
            kept += 1
            task_stats["images"] += 1
            task_stats["boxes"] += len(lines)
            stats["images"] += 1
            stats["boxes"] += len(lines)
        stats["tasks"].append(task_stats)
        print(
            f"[labels] {task_id}: {task_stats['images']} images, "
            f"{task_stats['boxes']} boxes ({subset})"
        )

    if args.coco:
        annotations_dir = out / "annotations"
        annotations_dir.mkdir(parents=True, exist_ok=True)
        for subset in ("train", "val"):
            (annotations_dir / f"instances_{subset}.json").write_text(
                json.dumps(coco_payload[subset], ensure_ascii=False), encoding="utf-8"
            )
        print(
            f"[labels] coco: "
            f"train={len(coco_payload['train']['images'])}/"
            f"{len(coco_payload['train']['annotations'])} "
            f"val={len(coco_payload['val']['images'])}/"
            f"{len(coco_payload['val']['annotations'])}"
        )

    dataset = {
        "path": str(out.resolve()),
        "train": "images/train",
        "val": "images/val",
        "names": {int(entry["id"]): entry["name"] for entry in classes},
    }
    (out / "dataset.yaml").write_text(yaml.safe_dump(dataset, sort_keys=False), encoding="utf-8")
    stats["per_class"] = dict(per_class.most_common())
    if split_payload is not None:
        stats["split"] = split_payload
    (out / "stats.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# 监督标签导出",
        "",
        f"- run: `{args.run}`",
        f"- images: {stats['images']}，boxes: {stats['boxes']}",
        f"- stride: {args.stride}，val-every: {args.val_every}",
        "",
        "| class | kind | boxes |",
        "|---|---|---:|",
    ]
    for name, count in per_class.most_common():
        lines.append(f"| {name} | {class_kind.get(name)} | {count} |")
    lines += ["", "| task | suite | subset | images | boxes |", "|---|---|---|---:|---:|"]
    for task in stats["tasks"]:
        lines.append(
            f"| {task['case_id']} | {task['suite']} | {task['subset']} | "
            f"{task['images']} | {task['boxes']} |"
        )
    (out / "stats.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[labels] out -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
