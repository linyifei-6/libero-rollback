"""Inference wrapper for the learned relation model (depth + mask features)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np

from .relation_features import (
    grasp_features,
    pair_features,
    project_eef,
    temporal_features,
)
from .schema import Detection, TrackRow


class LearnedRelationModel:
    def __init__(self, path: str | Path) -> None:
        bundle = joblib.load(path)
        self.models = {}
        self.thresholds = {}
        self.history: dict[tuple[str, str, str], list[list[float]]] = {}
        self.min_stable = 3
        self.temporal = {
            name: bool(item.get("temporal", True))
            for name, item in bundle.items()
            if isinstance(item, dict)
        }
        for name, item in bundle.items():
            if isinstance(item, dict) and "model" in item:
                self.models[name] = item["model"]
                self.thresholds[name] = float(item.get("threshold", 0.5))

    @staticmethod
    def _detection_for(track: TrackRow, detections: list[Detection]) -> Detection | None:
        for det in detections:
            if det.det_id == track.det_id:
                return det
        return None

    def predict(
        self,
        detections: list[Detection],
        tracks: list[TrackRow],
        robot_state: dict[str, Any],
        target_pairs: list[dict[str, str]],
        *,
        width: int,
        height: int,
        depth_map: np.ndarray | None = None,
        camera: dict[str, Any] | None = None,
        aperture: float | None = None,
        stable_by_track: dict[int, int] | None = None,
        grasping: bool = False,
    ) -> dict[str, dict[str, Any]]:
        stable_map = stable_by_track or {}
        eef_px = project_eef(camera, robot_state)
        preds: dict[str, dict[str, Any]] = {}
        pair_predictions: list[dict[str, Any]] = []
        for predicate in ("on", "in"):
            pairs = [t for t in target_pairs if t.get("predicate") == predicate]
            best: tuple[float, TrackRow, Detection] | None = None
            for target in pairs:
                objects = [t for t in tracks if t.class_name == target["object"]]
                fixtures = [d for d in detections if d.class_name == target["fixture"]]
                if not objects or not fixtures:
                    continue
                threshold = self.thresholds.get(predicate, 0.5)
                model = self.models.get(predicate)
                if model is None:
                    continue
                for obj in objects:
                    for fix in fixtures:
                        obj_det = self._detection_for(obj, detections)
                        base_features = pair_features(
                            obj.box_xyxy,
                            fix.box_xyxy,
                            width=width,
                            height=height,
                            aperture=aperture,
                            eef_px=eef_px,
                            obj_conf=obj.conf,
                            fix_conf=fix.conf,
                            stable=stable_map.get(obj.track_id, 0),
                            grasping=grasping,
                            is_in=predicate == "in",
                            depth_map=depth_map,
                            obj_mask=(obj_det.mask if obj_det else None),
                            fix_mask=fix.mask,
                            camera=camera,
                        )
                        key = (predicate, target["object"], target["fixture"])
                        if self.temporal.get(predicate, True):
                            history = self.history.setdefault(key, [])
                            features = base_features + temporal_features(history)
                            history.append(base_features)
                            self.history[key] = history[-5:]
                        else:
                            features = base_features
                        probability = float(model.predict_proba([features])[0, 1])
                        released = True
                        pair_state = "true" if probability >= threshold and released else "false"
                        pair_predictions.append(
                            {
                                "predicate": predicate,
                                "object": target["object"],
                                "fixture": target["fixture"],
                                "object_track": obj.track_id,
                                "fixture_det": fix.det_id,
                                "probability": probability,
                                "state": pair_state,
                                "released": released,
                            }
                        )
                        if (
                            released
                            and probability >= threshold
                            and (best is None or probability > best[0])
                        ):
                            best = (probability, obj, fix)
            if best is None:
                preds[predicate] = {
                    "state": "unknown",
                    "confidence": 0.0,
                    "reason": "target_pair_not_visible",
                    "entities": [],
                }
            else:
                probability, obj, fix = best
                threshold = self.thresholds.get(predicate, 0.5)
                preds[predicate] = {
                    "state": "true" if probability >= threshold else "false",
                    "confidence": round(probability, 3),
                    "reason": "learned_depth_mask_model",
                    "entities": [obj.track_id],
                    "fixture": fix.class_name,
                }

        preds["_pairs"] = pair_predictions
        model = self.models.get("grasped")
        recent = [
            t
            for t in tracks
            if t.class_name not in {"plate", "flat_stove", "wooden_cabinet"}
        ]
        if model is not None and recent:
            nearest = min(
                recent,
                key=lambda t: float(
                    np.hypot(
                        (t.box_xyxy[0] + t.box_xyxy[2]) / 2 - (eef_px[0] if eef_px else 0),
                        (t.box_xyxy[1] + t.box_xyxy[3]) / 2 - (eef_px[1] if eef_px else 0),
                    )
                ),
            )
            features = grasp_features(
                nearest.box_xyxy,
                width=width,
                height=height,
                aperture=aperture,
                eef_px=eef_px,
                obj_conf=nearest.conf,
                stable=stable_map.get(nearest.track_id, 0),
                grasping=grasping,
                depth_map=depth_map,
            )
            probability = float(model.predict_proba([features])[0, 1])
            threshold = self.thresholds.get("grasped", 0.5)
            preds["grasped"] = {
                "state": "true" if probability >= threshold else "false",
                "confidence": round(probability, 3),
                "reason": "learned_depth_mask_model",
                "entities": [nearest.track_id],
            }
        return preds
