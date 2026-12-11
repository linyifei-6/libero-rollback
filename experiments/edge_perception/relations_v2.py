"""Robot-state + 2-D relation rules (v2).

Honest scope: RGB-only frames plus proprioception.  ``grasped`` / ``touched``
use the gripper aperture and the projected end-effector; ``on`` / ``in`` are
2-D containment heuristics with hysteresis and a capped confidence.  ``open`` /
``closed`` stay ``unknown`` because without depth or object pose there is no
reliable visual state signal.

Every predicate returns ``{state, confidence, reason, entities, evidence_frames}``
so the offline validator can compute precision / recall / unknown rate.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from .schema import Detection, TrackRow

FIXTURE_CLASSES = {"flat_stove", "wooden_cabinet", "microwave", "basket", "plate"}
CONTAINER_CLASSES = {"basket", "microwave", "wooden_cabinet"}


def _project(camera: dict[str, Any], point: list[float]) -> tuple[float, float] | None:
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
    homogeneous = np.array([*point, 1.0], dtype=np.float64)
    projected = transform @ homogeneous
    if projected[2] <= 1e-6:
        return None
    return float(projected[0] / projected[2]), float(projected[1] / projected[2])


def _center(box: list[float]) -> tuple[float, float]:
    return (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0


def _containment(inner: list[float], outer: list[float]) -> float:
    ix1, iy1 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix2, iy2 = min(inner[2], outer[2]), min(inner[3], outer[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area = max(0.0, inner[2] - inner[0]) * max(0.0, inner[3] - inner[1])
    return inter / area if area > 0 else 0.0


class RelationEstimator:
    """Hysteretic state machine for grasp/touch and 2-D on/in candidates."""

    def __init__(
        self,
        camera: dict[str, Any] | None,
        *,
        targets: list[dict[str, str]] | None = None,
        grasp_aperture: float = 0.035,
        grasp_px: float = 40.0,
        touch_px: float = 35.0,
        n_grasp: int = 2,
        n_touch: int = 2,
        n_contact: int = 3,
    ) -> None:
        self.camera = camera
        self.targets: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for target in targets or []:
            predicate = str(target.get("predicate", "")).lower()
            obj = target.get("object")
            fixture = target.get("fixture")
            if predicate in {"on", "in"} and obj and fixture:
                self.targets[predicate].add((str(obj), str(fixture)))
        self.grasp_aperture = grasp_aperture
        self.grasp_px = grasp_px
        self.touch_px = touch_px
        self.n_grasp = n_grasp
        self.n_touch = n_touch
        self.n_contact = n_contact
        self._grasp = 0
        self._touch = 0
        self._contact: dict[str, int] = defaultdict(int)
        self._centers: dict[int, tuple[float, float]] = {}
        self._stable: dict[int, int] = defaultdict(int)
        self._grasping = False
        self._frames = 0

    @staticmethod
    def _aperture(robot_state: dict[str, Any]) -> float | None:
        qpos = robot_state.get("robot0_gripper_qpos")
        if qpos is None:
            return None
        return float(np.abs(np.asarray(qpos, dtype=float)).sum())

    def update(
        self,
        detections: list[Detection],
        tracks: list[TrackRow],
        robot_state: dict[str, Any],
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        self._frames += 1
        predicates: dict[str, dict[str, Any]] = {}
        events: list[dict[str, Any]] = []
        visible = [det for det in detections if det.conf >= 0.25]
        predicates["target_visible"] = {
            "state": "true" if visible else "false",
            "confidence": 0.9,
            "reason": "segmenter_visibility_only",
            "entities": [det.det_id for det in visible],
            "evidence_frames": [self._frames],
        }

        eef = robot_state.get("robot0_eef_pos")
        aperture = self._aperture(robot_state)
        eef_px = None
        if self.camera and eef is not None:
            eef_px = _project(self.camera, [float(v) for v in eef])

        nearest = None
        nearest_distance = None
        if eef_px is not None and tracks:
            for track in tracks:
                cx, cy = _center(track.box_xyxy)
                distance = float(np.hypot(cx - eef_px[0], cy - eef_px[1]))
                if nearest_distance is None or distance < nearest_distance:
                    nearest_distance = distance
                    nearest = track

        grasped = False
        touched = False
        if aperture is not None and nearest_distance is not None:
            self._grasp = (
                self._grasp + 1
                if aperture < self.grasp_aperture and nearest_distance <= self.grasp_px
                else 0
            )
            self._touch = (
                self._touch + 1 if nearest_distance <= self.touch_px else 0
            )
            grasped = self._grasp >= self.n_grasp
            touched = self._touch >= self.n_touch
            self._grasping = grasped or (
                aperture < self.grasp_aperture and nearest_distance <= self.grasp_px
            )
            if grasped:
                events.append(
                    {
                        "event": "grasped",
                        "track_id": getattr(nearest, "track_id", None),
                        "aperture": aperture,
                        "distance_px": nearest_distance,
                    }
                )

        predicates["grasped"] = {
            "state": "true" if grasped else ("false" if self._grasp == 0 else "unknown"),
            "confidence": 0.8 if grasped else 0.4,
            "reason": "gripper_aperture_and_2d_proximity",
            "entities": [getattr(nearest, "track_id", None)] if nearest else [],
            "evidence_frames": [self._frames],
        }
        predicates["touched"] = {
            "state": "true" if touched else ("false" if self._touch == 0 else "unknown"),
            "confidence": 0.7 if touched else 0.3,
            "reason": "eef_2d_proximity",
            "entities": [getattr(nearest, "track_id", None)] if nearest else [],
            "evidence_frames": [self._frames],
        }

        # Track per-object 2-D stability: a placed object stops moving.
        for track in tracks:
            center = _center(track.box_xyxy)
            previous = self._centers.get(track.track_id)
            if previous is not None:
                move = float(np.hypot(center[0] - previous[0], center[1] - previous[1]))
                self._stable[track.track_id] = (
                    self._stable[track.track_id] + 1 if move <= 10.0 else 0
                )
            self._centers[track.track_id] = center

        # Task-conditioned 2-D containment for on/in: only the task's target
        # object/fixture pairs are evaluated, so a bowl resting on an unrelated
        # table is not reported as "on the stove".
        for name in ("on", "in"):
            target_pairs = self.targets.get(name, set())
            if not target_pairs:
                predicates[name] = {
                    "state": "unknown",
                    "confidence": 0.0,
                    "reason": "no_task_target_for_predicate",
                    "entities": [],
                    "evidence_frames": [],
                }
                continue
            best = None
            seen_pair = False
            for det in visible:
                if det.class_name not in FIXTURE_CLASSES:
                    continue
                for track in tracks:
                    if (track.class_name, det.class_name) not in target_pairs:
                        continue
                    seen_pair = True
                    overlap = _containment(track.box_xyxy, det.box_xyxy)
                    # "on" is better observed as vertical adjacency (object bottom
                    # next to fixture top) than as box containment: a flat plate
                    # and a bowl on it barely overlap in 2-D.
                    obj_x1, _, obj_x2, obj_y2 = track.box_xyxy
                    _, fix_y1, _, _ = det.box_xyxy
                    horizontal = max(
                        0.0,
                        min(obj_x2, det.box_xyxy[2])
                        - max(obj_x1, det.box_xyxy[0]),
                    ) / max(1.0, obj_x2 - obj_x1)
                    gap = obj_y2 - fix_y1
                    on_adjacent = horizontal >= 0.5 and -20.0 <= gap <= 20.0
                    matched = on_adjacent if name == "on" else overlap >= 0.8
                    key = f"{name}:{track.track_id}:{det.class_name}"
                    released = not self._grasping
                    stable = self._stable.get(track.track_id, 0) >= 3
                    if matched and released and stable:
                        self._contact[key] = self._contact[key] + 1
                    else:
                        self._contact[key] = 0
                    if self._contact[key] >= self.n_contact and (
                        best is None or overlap > best[0]
                    ):
                        best = (overlap, track, det)
            if best is not None:
                overlap, track, det = best
                predicates[name] = {
                    "state": "true",
                    "confidence": min(0.75, float(overlap)),
                    "reason": "task_conditioned_2d_containment",
                    "entities": [track.track_id],
                    "fixture": det.class_name,
                    "evidence_frames": [self._frames],
                }
                key = f"{name}:{track.track_id}:{det.class_name}"
                if self._contact.get(key, 0) == self.n_contact:
                    events.append(
                        {
                            "event": name,
                            "track_id": track.track_id,
                            "fixture": det.class_name,
                            "containment": float(overlap),
                        }
                    )
            elif seen_pair:
                predicates[name] = {
                    "state": "false",
                    "confidence": 0.3,
                    "reason": "target_pair_visible_not_contained",
                    "entities": [],
                    "evidence_frames": [self._frames],
                }
            else:
                predicates[name] = {
                    "state": "unknown",
                    "confidence": 0.0,
                    "reason": "target_pair_not_visible",
                    "entities": [],
                    "evidence_frames": [],
                }

        for name in ("open", "closed"):
            predicates[name] = {
                "state": "unknown",
                "confidence": 0.0,
                "reason": "no_rgb_only_open_state_signal",
                "entities": [],
                "evidence_frames": [],
            }
        return predicates, events
