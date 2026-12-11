"""Greedy IoU tracker (ByteTrack-lite, no extra dependencies).

The plan allows "ByteTrack, or an equivalent lightweight tracker". This keeps
the same contract as ByteTrack (persistent ``track_id`` across short misses)
without pulling in a C++ build that the offline server cannot install.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from .schema import Detection, TrackRow


def iou(a: list[float], b: list[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    inter_x1, inter_y1 = max(ax1, bx1), max(ay1, by1)
    inter_x2, inter_y2 = min(ax2, bx2), min(ay2, by2)
    inter_w, inter_h = inter_x2 - inter_x1, inter_y2 - inter_y1
    if inter_w <= 0 or inter_h <= 0:
        return 0.0
    inter = inter_w * inter_h
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Track:
    track_id: int
    class_id: int
    class_name: str
    box_xyxy: list[float]
    conf: float
    age: int = 1
    misses: int = 0
    det_id: int = 0

    def as_row(self) -> TrackRow:
        return TrackRow(
            track_id=self.track_id,
            det_id=self.det_id,
            class_id=self.class_id,
            class_name=self.class_name,
            conf=self.conf,
            box_xyxy=self.box_xyxy,
            age=self.age,
        )


@dataclass
class TrackStats:
    started: int = 0
    finished: int = 0
    lengths: list[int] = field(default_factory=list)
    id_switches: int = 0

    def as_dict(self) -> dict[str, float | int]:
        lengths = self.lengths or [0]
        short = sum(1 for n in lengths if n <= 1)
        return {
            "tracks_started": self.started,
            "tracks_finished": self.finished,
            "mean_length": round(sum(lengths) / len(lengths), 2),
            "max_length": max(lengths),
            "singleton_ratio": round(short / len(lengths), 3),
            "id_switches": self.id_switches,
        }


class Tracker:
    def __init__(self, *, iou_threshold: float = 0.3, max_age: int = 2) -> None:
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self.tracks: list[Track] = []
        self.stats = TrackStats()
        self._ids = itertools.count(1)
        self._last_class_of_id: dict[int, int] = {}

    def update(self, detections: list[Detection]) -> list[TrackRow]:
        matches: dict[int, int] = {}  # det index -> track index
        used_tracks: set[int] = set()

        candidates: list[tuple[float, int, int]] = []
        for di, det in enumerate(detections):
            for ti, track in enumerate(self.tracks):
                if track.class_id != det.class_id:
                    continue
                score = iou(track.box_xyxy, det.box_xyxy)
                if score >= self.iou_threshold:
                    candidates.append((score, di, ti))
        candidates.sort(reverse=True)
        for score, di, ti in candidates:
            if di in matches or ti in used_tracks:
                continue
            matches[di] = ti
            used_tracks.add(ti)

        alive: list[Track] = []
        for ti, track in enumerate(self.tracks):
            if ti in used_tracks:
                di = next(d for d, t in matches.items() if t == ti)
                det = detections[di]
                track.box_xyxy = det.box_xyxy
                track.conf = det.conf
                track.det_id = det.det_id
                track.age += 1
                track.misses = 0
                alive.append(track)
            else:
                track.misses += 1
                if track.misses <= self.max_age:
                    alive.append(track)
                else:
                    self.stats.finished += 1
                    self.stats.lengths.append(track.age)

        for di, det in enumerate(detections):
            if di in matches:
                continue
            track_id = next(self._ids)
            track = Track(
                track_id=track_id,
                class_id=det.class_id,
                class_name=det.class_name,
                box_xyxy=det.box_xyxy,
                conf=det.conf,
                det_id=det.det_id,
            )
            previous = self._last_class_of_id.get(track_id)
            if previous is not None and previous != det.class_id:
                self.stats.id_switches += 1
            self._last_class_of_id[track_id] = det.class_id
            alive.append(track)
            self.stats.started += 1

        self.tracks = alive
        return [t.as_row() for t in self.tracks]

    def finish(self) -> None:
        for track in self.tracks:
            self.stats.finished += 1
            self.stats.lengths.append(track.age)
        self.tracks = []


class _KalmanTrack:
    """Constant-velocity Kalman state for one ByteTrack track."""

    _F = np.eye(8)
    _F[0, 4] = _F[1, 5] = _F[2, 6] = _F[3, 7] = 1.0
    _H = np.zeros((4, 8))
    _H[0, 0] = _H[1, 1] = _H[2, 2] = _H[3, 3] = 1.0
    _Q = np.diag([1e-2, 1e-2, 1e-2, 1e-2, 1e-1, 1e-1, 1e-1, 1e-1])
    _R = np.diag([1.0, 1.0, 1.0, 1.0])

    def __init__(self, track_id: int, detection: Detection) -> None:
        self.track_id = track_id
        self.class_id = detection.class_id
        self.class_name = detection.class_name
        self.det_id = detection.det_id
        self.mean = np.array(self._to_state(detection.box_xyxy), dtype=float)
        self.cov = np.diag([1.0, 1.0, 1.0, 1.0, 10.0, 10.0, 10.0, 10.0])
        self.age = 1
        self.hits = 1
        self.misses = 0

    @staticmethod
    def _to_state(box: list[float]) -> list[float]:
        x1, y1, x2, y2 = box
        return [(x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, 0, 0, 0, 0]

    @property
    def box(self) -> list[float]:
        cx, cy, w, h = self.mean[:4]
        return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]

    def predict(self) -> None:
        self.mean = self._F @ self.mean
        self.cov = self._F @ self.cov @ self._F.T + self._Q
        self.age += 1

    def update(self, detection: Detection) -> None:
        z = np.asarray(self._to_state(detection.box_xyxy)[:4], dtype=float)
        innovation = z - self._H @ self.mean
        S = self._H @ self.cov @ self._H.T + self._R
        gain = self.cov @ self._H.T @ np.linalg.inv(S)
        self.mean = self.mean + gain @ innovation
        self.cov = (np.eye(8) - gain @ self._H) @ self.cov
        self.class_id = detection.class_id
        self.class_name = detection.class_name
        self.det_id = detection.det_id
        self.hits += 1
        self.misses = 0

    def as_row(self) -> TrackRow:
        return TrackRow(
            track_id=self.track_id,
            det_id=self.det_id,
            class_id=self.class_id,
            class_name=self.class_name,
            conf=1.0,
            box_xyxy=[float(v) for v in self.box],
            age=self.age,
        )


class ByteTracker:
    """Two-stage (high/low confidence) ByteTrack-style association."""

    def __init__(
        self,
        *,
        high_threshold: float = 0.5,
        low_threshold: float = 0.1,
        iou_threshold: float = 0.3,
        low_iou_threshold: float = 0.5,
        max_age: int = 30,
        min_hits: int = 3,
    ) -> None:
        self.high_threshold = high_threshold
        self.low_threshold = low_threshold
        self.iou_threshold = iou_threshold
        self.low_iou_threshold = low_iou_threshold
        self.max_age = max_age
        self.min_hits = min_hits
        self.tracks: list[_KalmanTrack] = []
        self.stats = TrackStats()
        self._ids = itertools.count(1)

    def _associate(
        self,
        tracks: list[_KalmanTrack],
        detections: list[Detection],
        threshold: float,
    ) -> list[tuple[int, int]]:
        if not tracks or not detections:
            return []
        cost = np.ones((len(tracks), len(detections)))
        for ti, track in enumerate(tracks):
            for di, det in enumerate(detections):
                if track.class_id != det.class_id:
                    continue
                score = iou(track.box, det.box_xyxy)
                if score >= threshold:
                    cost[ti, di] = 1.0 - score
        rows, cols = linear_sum_assignment(cost)
        return [(ti, di) for ti, di in zip(rows, cols) if cost[ti, di] < 1.0]

    def update(self, detections: list[Detection]) -> list[TrackRow]:
        high = [d for d in detections if d.conf >= self.high_threshold]
        low = [d for d in detections if self.low_threshold <= d.conf < self.high_threshold]

        for track in self.tracks:
            track.predict()

        matched_tracks: set[int] = set()
        matched_dets: set[int] = set()
        for ti, di in self._associate(self.tracks, high, self.iou_threshold):
            self.tracks[ti].update(high[di])
            matched_tracks.add(ti)
            matched_dets.add(di)

        remaining_tracks = [
            index for index in range(len(self.tracks)) if index not in matched_tracks
        ]
        if remaining_tracks and low:
            local = [self.tracks[index] for index in remaining_tracks]
            for li, di in self._associate(local, low, self.low_iou_threshold):
                track_index = remaining_tracks[li]
                self.tracks[track_index].update(low[di])
                matched_tracks.add(track_index)

        alive: list[_KalmanTrack] = []
        for index, track in enumerate(self.tracks):
            if index in matched_tracks:
                alive.append(track)
                continue
            track.misses += 1
            if track.misses <= self.max_age:
                alive.append(track)
            else:
                self.stats.finished += 1
                self.stats.lengths.append(track.age)

        for di, det in enumerate(high):
            if di in matched_dets:
                continue
            track = _KalmanTrack(next(self._ids), det)
            alive.append(track)
            self.stats.started += 1

        self.tracks = alive
        return [t.as_row() for t in self.tracks if t.hits >= self.min_hits or t.age <= 1]

    def finish(self) -> None:
        for track in self.tracks:
            self.stats.finished += 1
            self.stats.lengths.append(track.age)
        self.tracks = []
