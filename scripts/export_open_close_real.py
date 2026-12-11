"""Export real open/closed fixture crops from recorded episodes (training only)."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

FIXTURES = ("wooden_cabinet_1", "white_cabinet_1", "microwave_1", "flat_stove_1")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def crop(image: np.ndarray, box: list[float], size: int = 160) -> np.ndarray:
    height, width = image.shape[:2]
    x1, y1, x2, y2 = [int(v) for v in box]
    pad = max(x2 - x1, y2 - y1) // 4
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(width, x2 + pad), min(height, y2 + pad)
    patch = image[y1:y2, x1:x2]
    if patch.size == 0:
        return cv2.resize(image, (size, size))
    return cv2.resize(patch, (size, size))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stride", type=int, default=5)
    args = parser.parse_args()
    (args.out / "images").mkdir(parents=True, exist_ok=True)
    rows = []
    for summary_path in sorted(args.run.rglob("*/*/seed-*/summary.json")):
        episode = summary_path.parent
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        atoms = summary.get("goal_atoms") or []
        fixture = None
        predicate = None
        for atom in atoms:
            name = str(atom[0]).lower()
            if name in {"open", "close", "turnon"}:
                predicate = name
                for argument in atom[1:]:
                    if not isinstance(argument, str):
                        continue
                    for prefix in FIXTURES:
                        if argument.startswith(prefix):
                            level = argument[len(prefix):].strip("_").replace("_region", "")
                            if level and "cabinet" in prefix:
                                fixture = f"{prefix}_cabinet_{level}"
                            else:
                                fixture = prefix
                            break
        if not fixture or not predicate:
            continue
        observations = [
            row
            for row in read_jsonl(episode / "observations.jsonl")
            if row.get("event") == "step" and row.get("images", {}).get("agentview")
        ]
        gt = {
            (row.get("phase"), row.get("step")): row
            for row in read_jsonl(episode / "ground_truth.jsonl")
            if row.get("event") == "step"
        }
        for row in observations[:: args.stride]:
            gt_row = gt.get((row.get("phase"), row.get("step")))
            if gt_row is None:
                continue
            bodies = [
                name
                for name in (gt_row.get("boxes") or {})
                if str(name).startswith(fixture)
            ]
            if not bodies:
                continue
            boxes = [gt_row["boxes"][name] for name in bodies]
            box = [
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ]
            if predicate == "turnon":
                x1, y1, x2, y2 = box
                width_px, height_px = x2 - x1, y2 - y1
                box = [x1, y1, x1 + 0.55 * width_px, y1 + 0.45 * height_px]
            image = cv2.imread(str(episode / row["images"]["agentview"]))
            if image is None:
                continue
            truth = None
            for atom in gt_row.get("atoms") or []:
                if str(atom["atom"][0]).lower() == predicate:
                    truth = bool(atom["truth"])
            if truth is None:
                continue
            patch = crop(image, box)
            open_truth = (not truth) if predicate == "close" else truth
            import hashlib

            tag = hashlib.md5(str(episode).encode()).hexdigest()[:8]
            filename = (
                f"{episode.parent.name}-{episode.name}-{tag}-{row['step']:06d}.jpg"
            )
            cv2.imwrite(str(args.out / "images" / filename), patch)
            rows.append(
                {
                    "image": f"images/{filename}",
                    "case": episode.parent.name,
                    "fixture": fixture,
                    "state": "open" if open_truth else "closed",
                    "label": int(open_truth),
                    "variation": row["step"],
                    "group": str(episode),
                }
            )
    with (args.out / "labels.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["image", "case", "fixture", "state", "label", "variation", "group"],
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"[real-open] {len(rows)} crops -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
