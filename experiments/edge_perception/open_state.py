"""Fixture open/closed classifier trained on scripted joint-state pairs."""

from __future__ import annotations

from pathlib import Path

import cv2
import joblib
import numpy as np


class OpenStateClassifier:
    def __init__(self, path: str | Path) -> None:
        self.cnn = {}
        if Path(path).suffix == ".pt":
            import torch
            from io import BytesIO

            bundle = torch.load(path, map_location="cpu", weights_only=True)
            for key, item in bundle["models"].items():
                self.cnn[key] = torch.jit.load(
                    BytesIO(item["torchscript"]), map_location="cpu"
                ).eval()
            self.size = int(bundle.get("size", 48))
            self.models = {}
            self.model = None
            self.threshold = float(bundle.get("threshold", 0.5))
            self.thresholds = {
                key: float(item.get("threshold", self.threshold))
                for key, item in bundle["models"].items()
            }
        else:
            bundle = joblib.load(path)
            self.size = int(bundle.get("size", 48))
            self.models = bundle.get("models") or {}
            self.model = bundle.get("model")
            self.threshold = float(bundle.get("threshold", 0.5))
            self.thresholds = {
                key: float(value.get("threshold", 0.5))
                for key, value in self.models.items()
            }

    def supports(self, key: str | None) -> bool:
        return key in self.cnn or key in self.models or self.model is not None

    def threshold_for(self, key: str | None = None) -> float:
        if key and key in self.thresholds:
            return self.thresholds[key]
        return self.threshold

    def features(self, crop_bgr: np.ndarray) -> list[float]:
        image = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        image = cv2.resize(image, (self.size, self.size))
        normalized = image.astype(np.float32) / 255.0
        edges = cv2.Canny(image, 50, 150).astype(np.float32) / 255.0
        resized = cv2.resize(crop_bgr, (self.size, self.size))
        hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
        hist = []
        for channel in range(3):
            values, _ = np.histogram(hsv[..., channel], bins=16, range=(0, 256))
            hist.extend((values / max(1, values.sum())).tolist())
        return [*normalized.reshape(-1).tolist(), *edges.reshape(-1).tolist(), *hist]

    def predict(
        self, frame_bgr: np.ndarray, box: list[float], key: str | None = None
    ) -> float:
        height, width = frame_bgr.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in box[:4]]
        pad = max(x2 - x1, y2 - y1) // 4
        x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
        x2, y2 = min(width, x2 + pad), min(height, y2 + pad)
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.size == 0:
            return 0.5
        if key in self.cnn:
            import torch
            resized = cv2.resize(crop, (self.size, self.size), interpolation=cv2.INTER_AREA)
            rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
            tensor = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).float() / 255
            with torch.inference_mode():
                return float(self.cnn[key](tensor).sigmoid().item())
        model = self.models.get(key, {}).get("model") if key else None
        if model is None:
            model = self.model
        if model is None:
            return 0.5
        return float(model.predict_proba([self.features(crop)])[0, 1])
