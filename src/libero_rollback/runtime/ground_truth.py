"""Per-step simulator ground truth for offline perception evaluation.

This file is **evaluation-only**: it is written next to the episode artifacts,
never read by the edge perception pipeline, and keeps simulator object poses
out of the model input.  It complements ``observations.jsonl``:

* ``observations.jsonl`` = what the robot/edge side may use (robot state, raw
  camera frames, no object poses);
* ``ground_truth.jsonl`` = simulator object body positions + camera parameters
  + goal/revoked truth, used only to score a perception model.

Schema ``schema_version = 1``::

    header: {schema_version, event: "header", case_id, seed, image,
             cameras: {name: {pos, mat, fovy, width, height}},
             body_names: [...], created_at}
    step:   {schema_version, event: "step", step, phase,
             objects: {body_name: [x, y, z]},
             boxes: {body_name: [x1, y1, x2, y2]},          # v2
             mask_file: "masks/000123.png",                  # v3, sampled
             atoms: [{atom: [predicate, ...], truth: bool}], # v3
             grasp_truth: {body_name: bool},                 # v3
             goal_truth, revoked_truth}

Only stdlib imports: the runner's module-boundary test must keep numpy/LIBERO
out of the module import graph.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

GT_SCHEMA_VERSION = 3


def _jsonable(value: Any) -> Any:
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


class GroundTruthLog:
    """Append-only JSONL of simulator object poses and camera parameters."""

    def __init__(
        self,
        path: str | Path,
        *,
        case_id: str,
        seed: int,
        cameras: Mapping[str, Mapping[str, Any]],
        body_names: Sequence[str],
        image_width: int,
        image_height: int,
        mask_stride: int = 10,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.schema_version = GT_SCHEMA_VERSION
        self.rows = 0
        self._handle: TextIO | None = self.path.open("w", encoding="utf-8", buffering=1)
        self._write(
            {
                "schema_version": self.schema_version,
                "event": "header",
                "case_id": str(case_id),
                "seed": int(seed),
                "image": {"width": int(image_width), "height": int(image_height)},
                "cameras": {str(name): _jsonable(spec) for name, spec in cameras.items()},
                "body_names": [str(name) for name in body_names],
                "mask_stride": int(mask_stride),
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
        )

    def _write(self, payload: Mapping[str, Any]) -> None:
        if self._handle is None:
            raise RuntimeError("ground-truth log is closed")
        self._handle.write(json.dumps(_jsonable(dict(payload)), ensure_ascii=False) + "\n")
        self._handle.flush()

    def log(
        self,
        *,
        step: int,
        phase: str,
        objects: Mapping[str, Sequence[float]],
        boxes: Mapping[str, Sequence[float]] | None = None,
        mask_file: str | None = None,
        atoms: Sequence[Mapping[str, Any]] | None = None,
        grasp_truth: Mapping[str, bool] | None = None,
        goal_truth: Any = None,
        revoked_truth: Any = None,
    ) -> None:
        row: dict[str, Any] = {
            "schema_version": self.schema_version,
            "event": "step",
            "step": int(step),
            "phase": str(phase),
            "objects": {str(name): [float(v) for v in pos] for name, pos in objects.items()},
        }
        if boxes is not None:
            row["boxes"] = {
                str(name): [float(v) for v in box] for name, box in boxes.items()
            }
        if mask_file is not None:
            row["mask_file"] = str(mask_file)
        if atoms is not None:
            row["atoms"] = _jsonable(list(atoms))
        if grasp_truth is not None:
            row["grasp_truth"] = {str(name): bool(value) for name, value in grasp_truth.items()}
        if goal_truth is not None:
            row["goal_truth"] = _jsonable(goal_truth)
        if revoked_truth is not None:
            row["revoked_truth"] = _jsonable(revoked_truth)
        self._write(row)
        self.rows += 1

    def close(self) -> None:
        if self._handle is not None:
            self._handle.flush()
            self._handle.close()
            self._handle = None

    def __enter__(self) -> GroundTruthLog:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False
