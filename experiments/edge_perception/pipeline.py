"""Per-video orchestration: decode -> segment -> track -> relations -> JSONL."""
from __future__ import annotations

import json
import resource
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .detector import Segmenter
from .relations import estimate
from .schema import FrameRecord, FrameTiming, JsonlWriter
from .tracker import Tracker
from .video import panel_top, probe, sample_frames


def _sync_cuda(device: str) -> None:
    try:
        import torch

        if device != "cpu" and torch.cuda.is_available():
            torch.cuda.synchronize()
    except Exception:
        pass


def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    arr = np.asarray(values, dtype=float)
    return {
        "mean": round(float(arr.mean()), 2),
        "p50": round(float(np.percentile(arr, 50)), 2),
        "p95": round(float(np.percentile(arr, 95)), 2),
        "max": round(float(arr.max()), 2),
    }


def _rss_mb() -> float:
    # ru_maxrss is KiB on Linux.
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def _reset_gpu_peak(device: str) -> None:
    try:
        import torch

        if device != "cpu" and torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
    except Exception:
        pass


def _gpu_peak_mb() -> float:
    try:
        import torch

        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / (1024.0**2), 1)
    except Exception:
        pass
    return 0.0


def run_video(
    *,
    segmenter: Segmenter,
    video_path: str | Path,
    case: str,
    suite: str,
    out_dir: str | Path,
    stride: int = 10,
    limit: int = 0,
    annotate: int = 0,
    warmup: int = 2,
    crop_panel: bool = True,
) -> dict[str, Any]:
    """Process one video; write ``<out>/<suite>/<case>.jsonl`` and return a summary."""

    video_path = Path(video_path)
    out_dir = Path(out_dir)
    meta = probe(video_path)
    jsonl_path = out_dir / suite / f"{case}.jsonl"
    frame_dir = out_dir / suite / "frames"

    decode_ms: list[float] = []
    detect_ms: list[float] = []
    track_ms: list[float] = []
    total_ms: list[float] = []
    class_counts: dict[str, int] = {}
    per_frame_dets: list[int] = []
    frames_with_detection = 0
    annotated = 0
    frames = 0

    tracker = Tracker()
    device = segmenter.config.device
    first_frame: np.ndarray | None = None
    crop_rows: int | None = None
    view_w, view_h = meta.width, meta.height
    _reset_gpu_peak(device)

    with JsonlWriter(jsonl_path) as writer:
        iterator = sample_frames(video_path, stride=stride, limit=limit)
        while True:
            # Decoding happens inside the generator, so it must be timed around
            # `next()`; timing the loop body only would report ~0 ms of decode.
            t_dec = time.perf_counter()
            try:
                frame_index, time_s, frame = next(iterator)
            except StopIteration:
                break
            dec_ms = (time.perf_counter() - t_dec) * 1000.0

            # Crop the composite: keep the robot view, drop the text status
            # panel at the bottom (see video.panel_top).
            if crop_rows is None:
                crop_rows = panel_top(frame) if crop_panel else 0
                view_h = crop_rows or meta.height
            view = frame[:crop_rows] if crop_rows else frame

            # Warm the model on the first frame so timing percentiles are not
            # dominated by lazy CUDA/context setup.
            if first_frame is None:
                first_frame = view
                for _ in range(max(0, warmup)):
                    segmenter.predict(view)

            _sync_cuda(device)
            t_det = time.perf_counter()
            detections = segmenter.predict(view)
            _sync_cuda(device)
            det_ms = (time.perf_counter() - t_det) * 1000.0

            t_track = time.perf_counter()
            tracks = tracker.update(detections)
            predicates, pairs = estimate(
                detections, width=view_w, height=view_h
            )
            trk_ms = (time.perf_counter() - t_track) * 1000.0

            tot_ms = dec_ms + det_ms + trk_ms

            detect_ms.append(det_ms)
            track_ms.append(trk_ms)
            total_ms.append(tot_ms)
            decode_ms.append(dec_ms)
            per_frame_dets.append(len(detections))
            frames += 1
            if detections:
                frames_with_detection += 1
            for det in detections:
                class_counts[det.class_name] = class_counts.get(det.class_name, 0) + 1

            record = FrameRecord(
                video=str(video_path),
                case=case,
                suite=suite,
                frame_index=frame_index,
                time_s=time_s,
                width=view_w,
                height=view_h,
                detections=detections,
                tracks=tracks,
                predicates=predicates,
                pairs_2d=pairs,
                timing=FrameTiming(
                    decode_ms=round(dec_ms, 2),
                    detect_ms=round(det_ms, 2),
                    track_ms=round(trk_ms, 2),
                    total_ms=round(tot_ms, 2),
                ),
                source={
                    "width": meta.width,
                    "height": meta.height,
                    "view": "agentview",
                    "panel_top": crop_rows,
                    "crop_xyxy": [0, 0, meta.width, view_h],
                },
            )
            writer.write(record)

            if annotate and annotated < annotate:
                from .report import draw_annotations

                frame_dir.mkdir(parents=True, exist_ok=True)
                draw_annotations(
                    view,
                    detections,
                    tracks,
                    frame_dir / f"{case}-f{frame_index:05d}.png",
                )
                annotated += 1

    tracker.finish()

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "suite": suite,
        "case": case,
        "video": str(video_path),
        "video_name": video_path.name,
        "width": meta.width,
        "height": meta.height,
        "fps": round(meta.fps, 3),
        "frame_count": meta.frame_count,
        "duration_s": round(meta.duration_s, 2),
        "crop": {
            "enabled": bool(crop_panel),
            "panel_top": crop_rows,
            "view": "agentview",
            "view_size": [view_w, view_h],
        },
        "sampling": {"stride": stride, "limit": limit},
        "frames_sampled": frames,
        "jsonl": str(jsonl_path),
        "jsonl_rows": writer.rows,
        "detections_total": int(sum(per_frame_dets)),
        "frames_with_detection": frames_with_detection,
        "coverage": round(frames_with_detection / frames, 3) if frames else 0.0,
        "detections_per_frame": _percentiles([float(v) for v in per_frame_dets]),
        "classes": dict(sorted(class_counts.items(), key=lambda kv: -kv[1])),
        "tracks": tracker.stats.as_dict(),
        "latency_ms": {
            "decode": _percentiles(decode_ms),
            "detect": _percentiles(detect_ms),
            "track": _percentiles(track_ms),
            "total": _percentiles(total_ms),
        },
        "rss_peak_mb": _rss_mb(),
        "cuda_peak_mb": _gpu_peak_mb(),
        "annotated_frames": annotated,
        "detector": {
            "backend": "ultralytics",
            "weights": Path(segmenter.config.weights).name,
            "weights_sha256": segmenter.weights_sha256,
            "imgsz": segmenter.config.imgsz,
            "conf": segmenter.config.conf,
            "device": segmenter.config.device,
        },
    }
    return summary


def write_summary(summary: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
