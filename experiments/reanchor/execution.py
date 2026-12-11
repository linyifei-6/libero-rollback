"""Proprioceptive Cartesian servo, skill guards and per-episode budget."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, dist

import numpy as np

from .memory import Memory, Pose


def rotation_error(target, source):
    # Shortest world-frame relative quaternion; LIBERO observations use xyzw.
    a = np.asarray(target, dtype=float)
    b = np.asarray(source, dtype=float)
    a /= np.linalg.norm(a)
    b /= np.linalg.norm(b)
    v = b[3] * a[:3] - a[3] * b[:3] - np.cross(a[:3], b[:3])
    w = np.dot(a, b)
    norm = np.linalg.norm(v)
    if norm < 1e-8:
        return np.zeros(3)
    return v * ((1 if w >= 0 else -1) * 2 * np.arctan2(norm, abs(w)) / norm)


def pose_error(now, target):
    return (
        dist(now.xyz, target.xyz),
        np.linalg.norm(rotation_error(target.quat, now.quat)),
        dist(now.q, target.q),
    )


def servo(now: Pose, target: Pose):
    linear = np.asarray(target.xyz) - now.xyz
    angular = rotation_error(target.quat, now.quat)
    # LIBERO relative OSC action scales: translation 0.05 m, rotation 0.5 rad.
    return np.r_[np.clip(linear / 0.05, -0.30, 0.30), np.clip(angular / 0.5, -0.35, 0.35), -1.0]


@dataclass(frozen=True)
class Settings:
    cadence: int = 5
    repair_steps: int = 600
    confirmations: int = 2
    threshold: float = 0.75
    margin: int = 15
    default_tail: int = 120
    references: dict[str, int] = field(default_factory=dict)
    skill_limit: int = 80
    stall_steps: int = 25

    def __post_init__(self):
        if (
            min(
                self.cadence,
                self.repair_steps,
                self.confirmations,
                self.default_tail,
                self.skill_limit,
                self.stall_steps,
            )
            < 1
            or self.margin < 0
            or not 0 < self.threshold <= 1
            or any(v <= 0 for v in self.references.values())
        ):
            raise ValueError("invalid recovery settings")


def budget(now, memory: Memory, remaining, settings):
    start = memory.frames[0].pose
    # Nominal straight-line servo cost. Recomputed online, not a calibrated planner.
    linear, angular, joints = pose_error(now, start)
    travel = ceil(max(linear / 0.015, angular / 0.175, joints / 0.05))
    stages = {}
    for key, rel in memory.relations.items():
        if rel.state == "true" or rel.last_true is None:
            continue
        reference = settings.references.get(key)
        local = None
        if rel.first_true is not None:
            begins = [
                i
                for entity in rel.entities
                for i in memory.interactions.get(entity, [])
                if i < rel.first_true
            ]
            if begins:
                local = rel.first_true - max(begins)
        available = [v for v in (local, reference) if v is not None]
        duration = ceil(sum(available) / len(available)) if available else settings.default_tail
        stage = tuple(rel.entities) or (key,)
        stages[stage] = max(duration, stages.get(stage, 0))
    tail = sum(stages.values())
    return dict(
        remaining=remaining,
        return_steps=travel,
        tail_steps=tail,
        margin=settings.margin,
        local=max(0, remaining - travel - tail - settings.margin),
    )
