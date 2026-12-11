"""Lightweight instance segmenter wrapper (Ultralytics YOLO11n-seg)."""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .schema import Detection


def file_sha256(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


@dataclass
class DetectorConfig:
    weights: str
    device: str = "0"
    imgsz: int = 640
    conf: float = 0.25
    iou: float = 0.5
    max_det: int = 30
    precision: str = "fp32"
    backend: str = "yolo"
    config_path: str | None = None


class Segmenter:
    """Thin wrapper so the pipeline never imports torch itself."""

    def __init__(self, config: DetectorConfig) -> None:
        from ultralytics import YOLO  # imported here: keeps `--help` fast

        self.config = config
        weights = Path(config.weights)
        if not weights.is_file():
            raise FileNotFoundError(f"weights not found: {weights}")
        self.weights_sha256 = file_sha256(weights)
        self.model = YOLO(str(weights))
        self.task = getattr(self.model, "task", "segment")
        names = getattr(self.model, "names", {}) or {}
        self.names = {int(k): str(v) for k, v in dict(names).items()}

    @property
    def class_names(self) -> list[str]:
        return [self.names[i] for i in sorted(self.names)]

    def predict(self, frame_bgr: np.ndarray) -> list[Detection]:
        results = self.model.predict(
            frame_bgr,
            device=self.config.device,
            imgsz=self.config.imgsz,
            conf=self.config.conf,
            iou=self.config.iou,
            max_det=self.config.max_det,
            verbose=False,
        )
        if not results:
            return []
        result = results[0]
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return []

        xyxy = boxes.xyxy.detach().cpu().numpy()
        conf = boxes.conf.detach().cpu().numpy()
        cls = boxes.cls.detach().cpu().numpy().astype(int)

        masks = getattr(result, "masks", None)
        mask_area: Sequence[float] | None = None
        mask_centroid: Sequence[Sequence[float]] | None = None
        if masks is not None and getattr(masks, "data", None) is not None and len(masks.data):
            area, centroid = _mask_stats(masks.data.detach().cpu().numpy())
            mask_area, mask_centroid = area, centroid

        detections: list[Detection] = []
        for i in range(len(xyxy)):
            detections.append(
                Detection(
                    det_id=i,
                    class_id=int(cls[i]),
                    class_name=self.names.get(int(cls[i]), str(cls[i])),
                    conf=float(conf[i]),
                    box_xyxy=[float(v) for v in xyxy[i][:4]],
                    mask_area_px=int(mask_area[i]) if mask_area is not None else None,
                    mask_centroid_px=(
                        [float(mask_centroid[i][0]), float(mask_centroid[i][1])]
                        if mask_centroid is not None
                        else None
                    ),
                )
            )
        return detections


def _mask_stats(masks: np.ndarray) -> tuple[list[int], list[tuple[float, float]]]:
    """Area (px) and centroid in *mask* coordinates, computed without full loops."""

    if masks.ndim == 2:
        masks = masks[None, ...]
    areas: list[int] = []
    centroids: list[tuple[float, float]] = []
    for mask in masks:
        binary = mask > 0.5
        area = int(binary.sum())
        areas.append(area)
        if area == 0:
            centroids.append((0.0, 0.0))
            continue
        ys, xs = np.nonzero(binary)
        centroids.append((float(xs.mean()), float(ys.mean())))
    return areas, centroids


class RTMDetSegmenter:
    """Instance segmenter backed by MMDetection's RTMDet-Ins-tiny config.

    Shares the ``predict()`` contract with :class:`Segmenter` so the pipeline is
    detector-agnostic.  Imports mmdet lazily: the YOLO environment can import
    this module without MMDetection installed.
    """

    def __init__(self, config: DetectorConfig) -> None:
        from mmdet.apis import init_detector

        self.config = config
        weights = Path(config.weights)
        if not weights.is_file():
            raise FileNotFoundError(f"weights not found: {weights}")
        self.weights_sha256 = file_sha256(weights)

        config_path = config.config_path
        if not config_path:
            import mmdet

            config_path = str(
                Path(mmdet.__file__).parent
                / ".mim/configs/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.py"
            )
        if not Path(config_path).is_file():
            raise FileNotFoundError(f"rtmdet config not found: {config_path}")
        self.config_path = config_path

        device = "cpu" if str(config.device) == "cpu" else f"cuda:{config.device}"
        self.model = init_detector(config_path, str(weights), device=device)
        if "rcnn" in self.model.test_cfg:
            self.model.test_cfg.rcnn.score_thr = config.conf
        else:
            self.model.test_cfg.score_thr = config.conf
        self.task = "segment"
        names = (self.model.dataset_meta or {}).get("classes") or {}
        self.names = {index: str(name) for index, name in enumerate(names)}

    @property
    def class_names(self) -> list[str]:
        return [self.names[index] for index in sorted(self.names)]

    def predict(self, frame_bgr: np.ndarray) -> list[Detection]:
        from mmdet.apis import inference_detector

        result = inference_detector(self.model, frame_bgr)
        instances = result.pred_instances
        boxes = instances.bboxes.detach().cpu().numpy()
        scores = instances.scores.detach().cpu().numpy()
        labels = instances.labels.detach().cpu().numpy().astype(int)

        mask_area: list[int] | None = None
        mask_centroid: list[list[float]] | None = None
        masks = getattr(instances, "masks", None)
        mask_data = getattr(masks, "data", None) if masks is not None else None
        if mask_data is not None and len(mask_data):
            arrays = np.stack(
                [
                    np.asarray(
                        mask.detach().cpu().numpy()
                        if hasattr(mask, "detach")
                        else mask,
                        dtype=np.uint8,
                    )
                    for mask in mask_data
                ]
            )
            area, centroid = _mask_stats(arrays)
            mask_area = area
            mask_centroid = [[float(x), float(y)] for x, y in centroid]

        detections: list[Detection] = []
        for i in range(len(boxes)):
            detections.append(
                Detection(
                    det_id=i,
                    class_id=int(labels[i]),
                    class_name=self.names.get(int(labels[i]), str(labels[i])),
                    conf=float(scores[i]),
                    box_xyxy=[float(v) for v in boxes[i][:4]],
                    mask_area_px=int(mask_area[i]) if mask_area is not None else None,
                    mask_centroid_px=(
                        [float(mask_centroid[i][0]), float(mask_centroid[i][1])]
                        if mask_centroid is not None
                        else None
                    ),
                    mask=(
                        arrays[i].astype(bool)
                        if mask_area is not None and i < len(arrays)
                        else None
                    ),
                )
            )
        return detections


def describe(config: DetectorConfig, sha256: str) -> dict[str, Any]:
    return {
        "backend": "mmdet" if config.backend == "rtmdet" else "ultralytics",
        "task": "segment",
        "weights": Path(config.weights).name,
        "weights_sha256": sha256,
        "config": Path(config.config_path).name if config.config_path else None,
        "imgsz": config.imgsz,
        "conf": config.conf,
        "iou": config.iou,
        "precision": config.precision,
        "device": config.device,
    }
