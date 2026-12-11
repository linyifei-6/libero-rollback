"""Per-category AP for a fine-tuned MMDetection model on a COCO val split."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from mmdet.apis import inference_detector, init_detector
from pycocotools.coco import COCO
from pycocotools.cocoeval import COCOeval


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--weights", required=True)
    parser.add_argument("--ann", required=True)
    parser.add_argument("--images", required=True)
    parser.add_argument("--device", default="0")
    args = parser.parse_args()

    coco = COCO(args.ann)
    image_ids = sorted(coco.getImgIds())
    model = init_detector(args.config, args.weights, device=f"cuda:{args.device}")

    results = []
    for image_id in image_ids:
        info = coco.loadImgs(image_id)[0]
        result = inference_detector(model, str(Path(args.images) / info["file_name"]))
        inst = result.pred_instances
        boxes = inst.bboxes.detach().cpu().numpy()
        scores = inst.scores.detach().cpu().numpy()
        labels = inst.labels.detach().cpu().numpy()
        for box, score, label in zip(boxes, scores, labels, strict=True):
            results.append(
                {
                    "image_id": int(image_id),
                    "category_id": int(label) + 1,
                    "bbox": [
                        float(box[0]),
                        float(box[1]),
                        float(box[2] - box[0]),
                        float(box[3] - box[1]),
                    ],
                    "score": float(score),
                }
            )

    coco_dt = coco.loadRes(results)
    evaluator = COCOeval(coco, coco_dt, "bbox")
    evaluator.evaluate()
    evaluator.accumulate()
    precision = evaluator.eval["precision"]  # [T, R, K, A, M]
    rows = []
    for index, category in enumerate(coco.cats.values()):
        ap = precision[:, :, index, 0, -1]
        ap = ap[ap > -1].mean() if (ap > -1).any() else 0.0
        rows.append((category["name"], float(ap)))
    rows.sort(key=lambda item: item[1], reverse=True)
    print(f"images={len(image_ids)} categories={len(rows)}")
    for name, ap in rows:
        print(f"{name:32s} AP={ap:.3f}")
    print(f"mAP={np.mean([ap for _, ap in rows]):.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
