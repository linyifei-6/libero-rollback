"""Feature extraction shared by training and evaluation of relation models."""

from __future__ import annotations

from typing import Any

import numpy as np

from .relations_v2 import _center, _containment, _project

PAIR_FEATURES = [
    "containment",
    "gap_norm",
    "horizontal",
    "iou",
    "obj_area_norm",
    "fix_area_norm",
    "obj_fix_area_ratio",
    "dx_norm",
    "dy_norm",
    "obj_w_norm",
    "obj_h_norm",
    "aperture",
    "eef_obj_dist_norm",
    "eef_fix_dist_norm",
    "stable_norm",
    "grasping",
    "obj_conf",
    "fix_conf",
    "is_in",
    "obj_depth",
    "fix_depth",
    "depth_diff",
    "obj_bottom_depth",
    "fix_top_depth",
    "depth_contact",
    "mask_containment",
    "mask_adjacent",
    "mask_iou",
    "obj_world_z",
    "fix_world_z",
    "world_z_diff",
]
GRASP_FEATURES = [
    "aperture",
    "eef_obj_dist_norm",
    "obj_area_norm",
    "obj_conf",
    "stable_norm",
    "grasping",
    "obj_w_norm",
    "obj_h_norm",
    "obj_depth",
]


def type_of(instance: str, classes: list[str]) -> str | None:
    for name in classes:
        if instance == name or instance.startswith(name + "_"):
            return name
    for name in classes:
        if name in instance:
            return name
    return None


def _iou(a: list[float], b: list[float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


TEMPORAL_BASE = [
    "containment",
    "gap_norm",
    "depth_contact",
    "mask_adjacent",
    "mask_containment",
    "stable_norm",
    "grasping",
    "eef_obj_dist_norm",
    "obj_depth",
    "fix_depth",
]
TEMPORAL_FEATURES = [
    f"{name}_{stat}" for name in TEMPORAL_BASE for stat in ("mean", "std")
]


def temporal_features(history: list[list[float]]) -> list[float]:
    if not history:
        return [0.0] * len(TEMPORAL_FEATURES)
    array = np.asarray(history, dtype=float)
    values: list[float] = []
    for name in TEMPORAL_BASE:
        index = PAIR_FEATURES.index(name)
        column = array[:, index]
        values.extend([float(column.mean()), float(column.std())])
    return values


def _box_depth(depth_map: np.ndarray | None, box: list[float]) -> float:
    if depth_map is None:
        return -1.0
    height, width = depth_map.shape[:2]
    x1 = max(0, min(width - 1, int(box[0])))
    x2 = max(0, min(width, int(box[2])))
    y1 = max(0, min(height - 1, int(box[1])))
    y2 = max(0, min(height, int(box[3])))
    if x2 <= x1 or y2 <= y1:
        return -1.0
    region = depth_map[y1:y2, x1:x2]
    return float(np.median(region))


def unproject(
    camera: dict[str, Any] | None, u: float, v: float, depth: float
) -> tuple[float, float, float] | None:
    if camera is None or depth <= 0:
        return None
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
    pixel = np.array([u * depth, v * depth, depth, 1.0])
    world = pose @ np.linalg.inv(intrinsic) @ pixel
    return float(world[0]), float(world[1]), float(world[2])


def pair_features(
    obj_box: list[float],
    fix_box: list[float],
    *,
    width: int,
    height: int,
    aperture: float | None,
    eef_px: tuple[float, float] | None,
    obj_conf: float,
    fix_conf: float,
    stable: int,
    grasping: bool,
    is_in: bool,
    depth_map: np.ndarray | None = None,
    obj_mask: np.ndarray | None = None,
    fix_mask: np.ndarray | None = None,
    camera: dict[str, Any] | None = None,
) -> list[float]:
    diagonal = max(1.0, (width**2 + height**2) ** 0.5)
    ox, oy = _center(obj_box)
    fx, fy = _center(fix_box)
    obj_area = max(0.0, obj_box[2] - obj_box[0]) * max(0.0, obj_box[3] - obj_box[1])
    fix_area = max(0.0, fix_box[2] - fix_box[0]) * max(0.0, fix_box[3] - fix_box[1])
    horizontal = max(
        0.0, min(obj_box[2], fix_box[2]) - max(obj_box[0], fix_box[0])
    ) / max(1.0, obj_box[2] - obj_box[0])
    if eef_px is None:
        eef_obj = -1.0
        eef_fix = -1.0
    else:
        eef_obj = float(np.hypot(ox - eef_px[0], oy - eef_px[1])) / diagonal
        eef_fix = float(np.hypot(fx - eef_px[0], fy - eef_px[1])) / diagonal
    obj_depth = _box_depth(depth_map, obj_box)
    fix_depth = _box_depth(depth_map, fix_box)
    obj_bottom_depth = -1.0
    fix_top_depth = -1.0
    if depth_map is not None:
        height_px, width_px = depth_map.shape[:2]
        ox1 = max(0, min(width_px - 1, int(obj_box[0])))
        ox2 = max(0, min(width_px, int(obj_box[2])))
        oy2 = max(1, min(height_px, int(obj_box[3])))
        strip = max(1, (oy2 - int(obj_box[1])) // 5)
        fx1 = max(0, min(width_px - 1, int(fix_box[0])))
        fx2 = max(0, min(width_px, int(fix_box[2])))
        fy1 = max(0, min(height_px - 1, int(fix_box[1])))
        fix_strip = max(1, (int(fix_box[3]) - fy1) // 5)
        if ox2 > ox1 and oy2 - strip >= 0:
            obj_bottom_depth = float(np.median(depth_map[oy2 - strip : oy2, ox1:ox2]))
        if fx2 > fx1:
            fix_top_depth = float(
                np.median(
                    depth_map[fy1 : min(height_px, fy1 + fix_strip), fx1:fx2]
                )
            )
    depth_contact = (
        abs(obj_bottom_depth - fix_top_depth)
        if obj_bottom_depth >= 0 and fix_top_depth >= 0
        else -1.0
    )
    mask_containment = -1.0
    mask_iou = -1.0
    mask_adjacent = -1.0
    if obj_mask is not None and fix_mask is not None and obj_mask.any():
        inter = float(np.logical_and(obj_mask, fix_mask).sum())
        obj_pixels = float(obj_mask.sum())
        fix_pixels = float(fix_mask.sum())
        mask_containment = inter / max(1.0, obj_pixels)
        mask_iou = inter / max(1.0, obj_pixels + fix_pixels - inter)
        dilated = obj_mask.copy()
        dilated[1:, :] |= obj_mask[:-1, :]
        dilated[:-1, :] |= obj_mask[1:, :]
        dilated[:, 1:] |= obj_mask[:, :-1]
        dilated[:, :-1] |= obj_mask[:, 1:]
        mask_adjacent = 1.0 if np.logical_and(dilated, fix_mask).any() else 0.0
    obj_world_z = fix_world_z = -1.0
    if depth_map is not None and camera is not None:
        if obj_depth >= 0 and fix_depth >= 0:
            obj_point = unproject(camera, ox, oy, obj_depth)
            fix_point = unproject(camera, fx, fy, fix_depth)
            if obj_point and fix_point:
                obj_world_z = obj_point[2]
                fix_world_z = fix_point[2]
    world_z_diff = (
        obj_world_z - fix_world_z
        if obj_world_z >= 0 and fix_world_z >= 0
        else -1.0
    )
    return [
        _containment(obj_box, fix_box),
        (obj_box[3] - fix_box[1]) / max(1.0, height),
        horizontal,
        _iou(obj_box, fix_box),
        obj_area / max(1.0, width * height),
        fix_area / max(1.0, width * height),
        obj_area / max(1.0, fix_area),
        (ox - fx) / max(1.0, width),
        (oy - fy) / max(1.0, height),
        (obj_box[2] - obj_box[0]) / max(1.0, width),
        (obj_box[3] - obj_box[1]) / max(1.0, height),
        aperture if aperture is not None else -1.0,
        eef_obj,
        eef_fix,
        min(stable, 20) / 20.0,
        1.0 if grasping else 0.0,
        float(obj_conf),
        float(fix_conf),
        1.0 if is_in else 0.0,
        obj_depth,
        fix_depth,
        obj_depth - fix_depth,
        obj_bottom_depth,
        fix_top_depth,
        depth_contact,
        mask_containment,
        mask_adjacent,
        mask_iou,
        obj_world_z,
        fix_world_z,
        world_z_diff,
    ]


def grasp_features(
    obj_box: list[float],
    *,
    width: int,
    height: int,
    aperture: float | None,
    eef_px: tuple[float, float] | None,
    obj_conf: float,
    stable: int,
    grasping: bool,
    depth_map: np.ndarray | None = None,
) -> list[float]:
    diagonal = max(1.0, (width**2 + height**2) ** 0.5)
    ox, oy = _center(obj_box)
    if eef_px is None:
        distance = -1.0
    else:
        distance = float(np.hypot(ox - eef_px[0], oy - eef_px[1])) / diagonal
    obj_area = max(0.0, obj_box[2] - obj_box[0]) * max(0.0, obj_box[3] - obj_box[1])
    return [
        aperture if aperture is not None else -1.0,
        distance,
        obj_area / max(1.0, width * height),
        float(obj_conf),
        min(stable, 20) / 20.0,
        1.0 if grasping else 0.0,
        (obj_box[2] - obj_box[0]) / max(1.0, width),
        (obj_box[3] - obj_box[1]) / max(1.0, height),
        _box_depth(depth_map, obj_box),
    ]


def project_eef(
    camera: dict[str, Any] | None, robot_state: dict[str, Any]
) -> tuple[float, float] | None:
    if camera is None:
        return None
    eef = robot_state.get("robot0_eef_pos")
    if eef is None:
        return None
    return _project(camera, [float(v) for v in eef])
