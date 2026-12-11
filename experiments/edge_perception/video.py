"""Video decoding and frame sampling (OpenCV only, no ffmpeg binary needed)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import cv2


@dataclass
class VideoMeta:
    path: str
    width: int
    height: int
    fps: float
    frame_count: int

    @property
    def duration_s(self) -> float:
        if self.fps <= 0:
            return 0.0
        return self.frame_count / self.fps


def probe(path: str | Path) -> VideoMeta:
    path = Path(path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {path}")
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    finally:
        cap.release()
    return VideoMeta(str(path), width, height, fps, frames)


def panel_top(frame: "cv2.typing.MatLike", *, dark: float = 60.0) -> int:
    """Detect where the dark status panel starts at the bottom of a composite frame.

    The recorded videos are 720x900 composites: robot view on top, a text status
    panel at the bottom (and a wrist inset inside the robot view). Running the
    detector on the text panel produces spurious ``tv`` / ``keyboard`` / ``clock``
    boxes, so the pipeline crops to the robot view first.
    """

    import numpy as np

    height = frame.shape[0]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    row_mean = gray.mean(axis=1)
    y = height - 1
    floor = int(height * 0.4)
    while y > floor and row_mean[y] <= dark:
        y -= 1
    top = y + 1
    if top >= height or top <= floor:
        return int(height * 0.57)
    return top


def sample_frames(
    path: str | Path,
    *,
    stride: int = 10,
    limit: int = 0,
    start: int = 0,
) -> Iterator[tuple[int, float, "cv2.typing.MatLike"]]:
    """Yield ``(frame_index, time_s, bgr_frame)`` for every ``stride``-th frame.

    Decoding is sequential: seeking per sample is unreliable for the mp4 files
    produced by the simulator, so we grab-and-drop instead.
    """

    if stride < 1:
        raise ValueError("stride must be >= 1")
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
    index = 0
    emitted = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if index >= start and (index - start) % stride == 0:
                time_s = index / fps if fps > 0 else 0.0
                yield index, time_s, frame
                emitted += 1
                if limit and emitted >= limit:
                    break
            index += 1
    finally:
        cap.release()
