"""Relation estimates from 2-D detections only.

Honesty rule from the plan: with RGB only (no depth, no object pose, no force
sensing) the pipeline must not claim contact, containment or metric geometry.
Every task predicate therefore reports ``unknown`` with a reason, and the
observable part (2-D pair geometry) is exported separately as ``pairs_2d`` so a
downstream stage can consume it without mistaking it for truth.
"""

from __future__ import annotations

from typing import Any

from .schema import Detection

# Task predicates the AC/IE evaluator cares about. Kept explicit so a future
# relation classifier has a fixed output contract.
TASK_PREDICATES: tuple[str, ...] = (
    "on",
    "in",
    "next_to",
    "above",
    "grasped",
    "touched",
    "open",
    "closed",
)

UNKNOWN_REASON = "rgb_only_no_depth_or_object_pose"


def _center(det: Detection) -> tuple[float, float]:
    x1, y1, x2, y2 = det.box_xyxy
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


def _containment(inner: list[float], outer: list[float]) -> float:
    ix1, iy1 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix2, iy2 = min(inner[2], outer[2]), min(inner[3], outer[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_inner = max(0.0, inner[2] - inner[0]) * max(0.0, inner[3] - inner[1])
    return inter / area_inner if area_inner > 0 else 0.0


def estimate(
    detections: list[Detection],
    *,
    width: int,
    height: int,
    visible_conf: float = 0.25,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(predicates, pairs_2d)`` for one frame."""

    predicates: dict[str, dict[str, Any]] = {}
    for name in TASK_PREDICATES:
        predicates[name] = {"state": "unknown", "reason": UNKNOWN_REASON, "evidence": None}

    # Only the objects the segmenter actually saw are "present"; that is a
    # visibility statement, not a relation.
    visible = [d for d in detections if d.conf >= visible_conf]
    predicates["target_visible"] = {
        "state": "true" if visible else "false",
        "reason": "segmenter_visibility_only",
        "evidence": {"n_visible": len(visible)},
    }

    pairs: list[dict[str, Any]] = []
    diagonal = max(1.0, (width**2 + height**2) ** 0.5)
    for i in range(len(visible)):
        for j in range(i + 1, len(visible)):
            a, b = visible[i], visible[j]
            ax, ay = _center(a)
            bx, by = _center(b)
            dist = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5
            pairs.append(
                {
                    "a": {"class": a.class_name, "det_id": a.det_id, "track": None},
                    "b": {"class": b.class_name, "det_id": b.det_id, "track": None},
                    "dx_px": round(bx - ax, 2),
                    "dy_px": round(by - ay, 2),
                    "dist_px": round(dist, 2),
                    "dist_norm": round(dist / diagonal, 4),
                    "bbox_containment": round(_containment(b.box_xyxy, a.box_xyxy), 4),
                    "caveat": "2d_only",
                }
            )
    return predicates, pairs
