"""Sensor frames, interaction history and confirmed relation transitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO

import numpy as np
from PIL import Image

SENSOR_FIELDS = (
    "agentview_image",
    "robot0_eye_in_hand_image",
    "robot0_joint_pos",
    "robot0_joint_vel",
    "robot0_eef_pos",
    "robot0_eef_quat",
    "robot0_eef_mat",
    "robot0_gripper_qpos",
    "robot0_gripper_qvel",
)


def vector(obs, key, size):
    value = np.asarray(obs[key], dtype=float)
    if value.shape != (size,) or not np.isfinite(value).all():
        raise ValueError(f"invalid proprioception: {key}")
    return tuple(value.tolist())


@dataclass(frozen=True)
class Pose:
    q: tuple
    xyz: tuple
    quat: tuple
    fingers: tuple

    @classmethod
    def read(cls, obs):
        quat = vector(obs, "robot0_eef_quat", 4)
        if np.linalg.norm(quat) < 1e-8:
            raise ValueError("invalid proprioception: zero robot0_eef_quat")
        return cls(
            vector(obs, "robot0_joint_pos", 7),
            vector(obs, "robot0_eef_pos", 3),
            quat,
            vector(obs, "robot0_gripper_qpos", 2),
        )


@dataclass
class Frame:
    step: int
    pose: Pose
    jpeg: bytes
    last_action: list | None

    @classmethod
    def capture(cls, step, obs, pose, action):
        # Same LIBERO camera convention as the frozen pi05 adapter. No overlays.
        cameras = [
            np.asarray(obs[key])[::-1, ::-1]
            for key in ("agentview_image", "robot0_eye_in_hand_image")
            if key in obs
        ]
        if "agentview_image" not in obs:
            raise ValueError("agentview_image required")
        image = Image.fromarray(np.concatenate(cameras, axis=1))
        image.thumbnail((512, 256))
        with BytesIO() as data:
            image.convert("RGB").save(data, format="JPEG", quality=80)
            return cls(step, pose, data.getvalue(), action)

    def metadata(self):
        return {
            "frame": self.step,
            "q": self.pose.q,
            "xyz": self.pose.xyz,
            "quat_xyzw": self.pose.quat,
            "fingers": self.pose.fingers,
            "last_action": self.last_action,
        }


@dataclass
class Relation:
    entities: tuple
    first_true: int | None = None
    last_true: int | None = None
    misses: int = 0
    state: str = "unknown"


@dataclass
class Memory:
    threshold: float = 0.75
    frames: dict[int, Frame] = field(default_factory=dict)
    relations: dict[str, Relation] = field(default_factory=dict)
    interactions: dict[str, list[int]] = field(default_factory=dict)

    def update(self, result, step, *, record_interactions, min_confidence=None):
        cutoff = self.threshold if min_confidence is None else min_confidence
        reported = {r["id"]: r for r in result["relations"]}
        for name in self.relations.keys() | reported.keys():
            item = reported.get(name)
            relation = self.relations.setdefault(name, Relation(tuple()))
            state = "unknown"
            if item and item["confidence"] >= cutoff:
                entities = tuple(sorted(set(item["entities"])))
                if not relation.entities or relation.entities == entities:
                    relation.entities = entities
                    state = item["state"]
            relation.state = state
            if state == "true":
                if relation.first_true is None:
                    relation.first_true = step
                relation.last_true = step
            if state == "false" and relation.last_true is not None:
                relation.misses += 1
            else:
                relation.misses = 0
        if record_interactions:
            for event in result["interactions"]:
                frames = self.interactions.setdefault(event["entity"], [])
                if event["before"] not in frames:
                    frames.append(event["before"])

    def candidates(self, relation, *, limit=6):
        result = {"Start": self.frames[0]}
        indices = {
            i
            for name in relation.entities
            for i in self.interactions.get(name, [])
            if 0 < i < relation.last_true
        }
        for i in sorted(indices, reverse=True)[:limit]:
            result[f"frame-{i}"] = self.frames[i]
        return result

    def summary(self):
        return {
            k: {"entities": v.entities, "state": v.state, "last_true": v.last_true}
            for k, v in self.relations.items()
        }
