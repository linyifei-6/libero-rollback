"""Per-step observation log (JSONL) for offline edge-perception replay.

One row per simulator step, flushed immediately, so an interrupted episode still
keeps the state history up to its last completed step.  The log is additive: it
lives next to ``video.mp4`` and never changes the existing ``trace.jsonl`` /
``summary.json`` schemas.  Enable it with ``--dump-observations``.

Schema ``schema_version = 1``::

    header:    {schema_version, event: "header", case_id, seed, level, param,
                video_fps, camera, fields, created_at}
    step:      {schema_version, event: "step", phase, step, video_frame, action,
                robot0_joint_pos, robot0_joint_vel, robot0_eef_pos,
                robot0_eef_quat, robot0_eef_mat, robot0_gripper_qpos,
                robot0_gripper_qvel, goal_truth, revoked_truth, all_done,
                injected}
    injection: {schema_version, event: "injection", step, video_frame, injection}

``phase`` is one of ``init``, ``init_settle``, ``rollout``, ``injection``,
``settle_after_injection`` and ``repair`` (post-injection rollout).

``video_frame`` is the 0-based index of the frame the video recorder writes for
that step (``None`` when video is off or the state predates the recorder).
Event cards insert extra frames, so map video frames through this field instead
of assuming ``video_frame == step``.

This module deliberately imports only the stdlib: the runner's module-boundary
test asserts that importing it never pulls numpy/torch/LIBERO into the process.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO

OBSERVATION_SCHEMA_VERSION = 1

#: Sensor fields copied from the LIBERO observation.  This is the same set the
#: reanchor sensor-only path consumes (``experiments/reanchor/memory.py``).
OBSERVATION_FIELDS = (
    "robot0_joint_pos",
    "robot0_joint_vel",
    "robot0_eef_pos",
    "robot0_eef_quat",
    "robot0_eef_mat",
    "robot0_gripper_qpos",
    "robot0_gripper_qvel",
)


def _jsonable(value: Any) -> Any:
    """Convert numpy-like values to JSON primitives without importing numpy."""

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return _jsonable(tolist())
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)


class ObservationLog:
    """Append-only JSONL history of per-step robot state."""

    def __init__(
        self,
        path: str | Path,
        *,
        case_id: str,
        seed: int,
        level: str | None = None,
        param: str | None = None,
        video_fps: int | None = None,
        camera: int | None = None,
        images_dir: str | Path | None = None,
        image_format: str = "jpg",
        image_quality: int = 95,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.schema_version = OBSERVATION_SCHEMA_VERSION
        self.rows = 0
        self.injections = 0
        self.images = 0
        self.images_dir = Path(images_dir) if images_dir is not None else None
        if self.images_dir is not None:
            self.images_dir.mkdir(parents=True, exist_ok=True)
        self.image_format = str(image_format).lower().lstrip(".")
        self.image_quality = int(image_quality)
        self._handle: TextIO | None = self.path.open("w", encoding="utf-8", buffering=1)
        self._write(
            {
                "schema_version": self.schema_version,
                "event": "header",
                "case_id": str(case_id),
                "seed": int(seed),
                "level": level,
                "param": param,
                "video_fps": video_fps,
                "camera": camera,
                "fields": list(OBSERVATION_FIELDS),
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
        )

    def _write(self, payload: Mapping[str, Any]) -> None:
        if self._handle is None:
            raise RuntimeError("observation log is closed")
        self._handle.write(json.dumps(_jsonable(dict(payload)), ensure_ascii=False) + "\n")
        self._handle.flush()

    def _save_image(self, value: Any, stem: str) -> str:
        """Write one raw camera frame and return its episode-relative path."""

        try:
            import numpy as np
            from PIL import Image
        except ImportError as exc:  # pragma: no cover - runtime extra missing
            raise RuntimeError(
                "dumping camera images needs numpy + Pillow (runtime extra)"
            ) from exc
        array = np.asarray(value, dtype=np.uint8)
        if array.ndim == 3 and array.shape[2] == 3:
            # LIBERO renders agentview / wrist upside down.  The annotated video
            # flips them, so store raw frames in the same upright orientation.
            array = array[::-1]
        name = f"{self.rows:06d}-{stem}.{self.image_format}"
        path = self.images_dir / name  # type: ignore[union-attr]
        image = Image.fromarray(array)
        if self.image_format in {"jpg", "jpeg"}:
            image.save(path, quality=self.image_quality)
        else:
            image.save(path)
        self.images += 1
        return str(path.relative_to(self.path.parent))

    def _save_images(self, obs: Mapping[str, Any] | None) -> dict[str, str] | None:
        if self.images_dir is None or not isinstance(obs, Mapping):
            return None
        saved: dict[str, str] = {}
        for key, stem in (
            ("agentview_image", "agentview"),
            ("robot0_eye_in_hand_image", "wrist"),
        ):
            value = obs.get(key)
            if value is not None:
                saved[stem] = self._save_image(value, stem)
        return saved or None

    def log(
        self,
        *,
        phase: str,
        step: int,
        obs: Mapping[str, Any] | None,
        action: Any = None,
        video_frame: int | None = None,
        goal_truth: Any = None,
        revoked_truth: Any = None,
        all_done: bool | None = None,
        injected: bool | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        """Append one step row; safe to call for every simulator transition."""

        row: dict[str, Any] = {
            "schema_version": self.schema_version,
            "event": "step",
            "phase": str(phase),
            "step": int(step),
            "video_frame": None if video_frame is None else int(video_frame),
            "action": _jsonable(action),
        }
        if obs:
            for name in OBSERVATION_FIELDS:
                value = obs.get(name) if isinstance(obs, Mapping) else None
                if value is not None:
                    row[name] = _jsonable(value)
        if goal_truth is not None:
            row["goal_truth"] = _jsonable(goal_truth)
        if revoked_truth is not None:
            row["revoked_truth"] = _jsonable(revoked_truth)
        if all_done is not None:
            row["all_done"] = bool(all_done)
        if injected is not None:
            row["injected"] = bool(injected)
        if extra:
            row.update(_jsonable(dict(extra)))
        if self.images_dir is not None:
            images = self._save_images(obs)
            if images:
                row["images"] = images
        self._write(row)
        self.rows += 1

    def injection(
        self,
        *,
        step: int,
        injection: Mapping[str, Any],
        video_frame: int | None = None,
    ) -> None:
        """Record the injection decision payload as its own event row."""

        self._write(
            {
                "schema_version": self.schema_version,
                "event": "injection",
                "step": int(step),
                "video_frame": None if video_frame is None else int(video_frame),
                "injection": _jsonable(injection),
            }
        )
        self.injections += 1

    def close(self) -> None:
        if self._handle is not None:
            self._handle.flush()
            self._handle.close()
            self._handle = None

    def __enter__(self) -> ObservationLog:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False
