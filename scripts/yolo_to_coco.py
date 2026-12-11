"""Convert the YOLO-format LIBERO label export to COCO JSON for MMDetection."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml


def convert(split: str, root: Path, names: dict[int, str]) -> dict:
    images = []
    annotations = []
    ann_id = 1
    image_dir = root / "images" / split
    label_dir = root / "labels" / split
    for image_id, image_path in enumerate(sorted(image_dir.glob("*.jpg")), 1):
        width = height = 256
        try:
            from PIL import Image

            with Image.open(image_path) as handle:
                width, height = handle.size
        except Exception:
            pass
        images.append(
            {
                "id": image_id,
                "file_name": image_path.name,
                "width": int(width),
                "height": int(height),
            }
        )
        label_path = label_dir / f"{image_path.stem}.txt"
        if not label_path.is_file():
            continue
        for line in label_path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) != 5:
                continue
            cls, cx, cy, bw, bh = parts
            cls = int(cls)
            cx, cy, bw, bh = (float(v) for v in (cx, cy, bw, bh))
            x = (cx - bw / 2) * width
            y = (cy - bh / 2) * height
            w = bw * width
            h = bh * height
            annotations.append(
                {
                    "id": ann_id,
                    "image_id": image_id,
                    "category_id": cls + 1,
                    "bbox": [round(x, 2), round(y, 2), round(w, 2), round(h, 2)],
                    "area": round(w * h, 2),
                    "iscrowd": 0,
                }
            )
            ann_id += 1
    categories = [
        {"id": index + 1, "name": name} for index, name in sorted(names.items())
    ]
    return {
        "images": images,
        "annotations": annotations,
        "categories": categories,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args()
    data = yaml.safe_load((args.dataset / "dataset.yaml").read_text(encoding="utf-8"))
    names = {int(key): str(value) for key, value in data["names"].items()}
    out = args.dataset / "annotations"
    out.mkdir(parents=True, exist_ok=True)
    for split in ("train", "val"):
        payload = convert(split, args.dataset, names)
        path = out / f"instances_{split}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(
            f"[coco] {split}: images={len(payload['images'])} "
            f"annotations={len(payload['annotations'])} categories={len(payload['categories'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
