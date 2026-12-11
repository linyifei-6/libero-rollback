"""Record shapes shared by the pipeline, the writer and the report."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, TextIO

from . import SCHEMA_VERSION


@dataclass
class Detection:
    det_id: int
    class_id: int
    class_name: str
    conf: float
    box_xyxy: list[float]
    mask_area_px: int | None = None
    mask_centroid_px: list[float] | None = None
    mask: Any = field(default=None, repr=False, compare=False)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("mask", None)
        return payload


@dataclass
class TrackRow:
    track_id: int
    det_id: int
    class_id: int
    class_name: str
    conf: float
    box_xyxy: list[float]
    age: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FrameTiming:
    decode_ms: float
    detect_ms: float
    track_ms: float
    total_ms: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FrameRecord:
    video: str
    case: str
    suite: str
    frame_index: int
    time_s: float
    width: int
    height: int
    detections: list[Detection] = field(default_factory=list)
    tracks: list[TrackRow] = field(default_factory=list)
    predicates: dict[str, dict[str, Any]] = field(default_factory=dict)
    pairs_2d: list[dict[str, Any]] = field(default_factory=list)
    timing: FrameTiming | None = None
    source: dict[str, Any] | None = None
    schema_version: int = SCHEMA_VERSION

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "video": self.video,
            "case": self.case,
            "suite": self.suite,
            "frame": {"index": self.frame_index, "time_s": round(self.time_s, 4)},
            "image": {"width": self.width, "height": self.height},
            "detections": [d.as_dict() for d in self.detections],
            "tracks": [t.as_dict() for t in self.tracks],
            "relations": {"predicates": self.predicates, "pairs_2d": self.pairs_2d},
        }
        if self.source is not None:
            payload["source"] = self.source
        if self.timing is not None:
            payload["timing"] = self.timing.as_dict()
        return payload


class JsonlWriter:
    """Append-only JSONL sink; one row per sampled frame."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: TextIO = self.path.open("w", encoding="utf-8")
        self.rows = 0

    def write(self, record: FrameRecord) -> None:
        self._fh.write(json.dumps(record.as_dict(), ensure_ascii=False) + "\n")
        self.rows += 1

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> JsonlWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
