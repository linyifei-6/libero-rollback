"""Aggregation, annotated frames and the Markdown result table."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np

from .schema import Detection, TrackRow

_PALETTE = [
    (220, 50, 40),
    (30, 120, 220),
    (30, 160, 70),
    (200, 120, 20),
    (140, 60, 200),
    (20, 150, 150),
    (90, 90, 90),
]


def draw_annotations(
    frame: np.ndarray,
    detections: list[Detection],
    tracks: list[TrackRow],
    path: str | Path,
) -> Path:
    """Draw boxes + track ids; colours are keyed by track id."""

    canvas = frame.copy()
    by_det = {row.det_id: row for row in tracks}
    for det in detections:
        row = by_det.get(det.det_id)
        colour = _PALETTE[(row.track_id if row else det.det_id) % len(_PALETTE)]
        x1, y1, x2, y2 = (int(v) for v in det.box_xyxy)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), colour, 2)
        label = f"#{row.track_id} " if row else ""
        label += f"{det.class_name} {det.conf:.2f}"
        ty = max(14, y1 - 6)
        cv2.putText(canvas, label, (x1, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 3, cv2.LINE_AA)
        cv2.putText(canvas, label, (x1, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 1, cv2.LINE_AA)
        if det.mask_centroid_px:
            cx, cy = int(det.mask_centroid_px[0]), int(det.mask_centroid_px[1])
            cv2.circle(canvas, (cx, cy), 3, colour, -1)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), canvas)
    return path


def aggregate(summaries: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(summaries)
    if not rows:
        return {"videos": 0}
    frames = sum(r["frames_sampled"] for r in rows)
    dets = sum(r["detections_total"] for r in rows)
    frames_with_det = sum(r.get("frames_with_detection", 0) for r in rows)
    classes: dict[str, int] = {}
    for r in rows:
        for name, count in r["classes"].items():
            classes[name] = classes.get(name, 0) + count
    detect_p50 = [r["latency_ms"]["detect"]["p50"] for r in rows]
    detect_p95 = [r["latency_ms"]["detect"]["p95"] for r in rows]
    decode_p50 = [r["latency_ms"]["decode"]["p50"] for r in rows]
    total_p50 = [r["latency_ms"]["total"]["p50"] for r in rows]
    return {
        "videos": len(rows),
        "frames": frames,
        "detections": dets,
        "frames_with_detection": frames_with_det,
        "coverage": round(frames_with_det / frames, 3) if frames else 0.0,
        "detections_per_frame": round(dets / frames, 2) if frames else 0.0,
        "fps_throughput": round(frames / (sum(total_p50) / 1000.0 * len(rows) / max(1, len(rows))), 2)
        if total_p50
        else 0.0,
        "classes": dict(sorted(classes.items(), key=lambda kv: -kv[1])),
        "detect_ms_p50_median": round(float(np.median(detect_p50)), 2) if detect_p50 else 0.0,
        "detect_ms_p95_median": round(float(np.median(detect_p95)), 2) if detect_p95 else 0.0,
        "per_frame_ms_p50_median": round(float(np.median(total_p50)), 2) if total_p50 else 0.0,
        "decode_ms_p50_median": round(float(np.median(decode_p50)), 2) if decode_p50 else 0.0,
        "rss_peak_mb_max": max(r["rss_peak_mb"] for r in rows),
        "cuda_peak_mb_max": max(r.get("cuda_peak_mb", 0.0) for r in rows),
        "tracks_started": sum(r["tracks"]["tracks_started"] for r in rows),
        "singleton_ratio_mean": round(
            float(np.mean([r["tracks"]["singleton_ratio"] for r in rows])), 3
        ),
        "by_suite": _by_suite(rows),
    }


def _by_suite(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = out.setdefault(
            row["suite"],
            {"videos": 0, "frames": 0, "detections": 0, "frames_with_detection": 0, "detect_p50": []},
        )
        entry["videos"] += 1
        entry["frames"] += row["frames_sampled"]
        entry["detections"] += row["detections_total"]
        entry["frames_with_detection"] += row.get("frames_with_detection", 0)
        entry["detect_p50"].append(row["latency_ms"]["detect"]["p50"])
    for entry in out.values():
        entry["detections_per_frame"] = (
            round(entry["detections"] / entry["frames"], 2) if entry["frames"] else 0.0
        )
        entry["coverage"] = (
            round(entry["frames_with_detection"] / entry["frames"], 3) if entry["frames"] else 0.0
        )
        entry["detect_ms_p50"] = round(float(np.median(entry.pop("detect_p50"))), 2)
    return dict(sorted(out.items()))


def render_markdown(report: dict[str, Any], *, title: str, meta: dict[str, str]) -> str:
    agg = report["aggregate"]
    lines: list[str] = [f"# {title}", ""]
    for key, value in meta.items():
        lines.append(f"> {key}：{value}")
    lines += [
        "",
        "## 1. 汇总",
        "",
        f"- 视频数 **{agg['videos']}**，采样帧 **{agg['frames']}**，检测框 **{agg['detections']}**"
        f"（{agg['detections_per_frame']}/帧）；**有检测帧占比 {agg['coverage']:.1%}**"
        f"（{agg['frames_with_detection']}/{agg['frames']}）",
        f"- 单帧检测延迟 p50 中位数 **{agg['detect_ms_p50_median']} ms**，"
        f"p95 中位数 **{agg['detect_ms_p95_median']} ms**；端到端单帧 p50 **{agg['per_frame_ms_p50_median']} ms**",
        f"- 峰值 RSS **{agg['rss_peak_mb_max']} MB**；新建轨迹 **{agg['tracks_started']}**，"
        f"单帧轨迹占比 **{agg['singleton_ratio_mean']}**",
        f"- 解码 p50 中位数 **{agg['decode_ms_p50_median']} ms**",
        "",
        "## 2. 分 suite",
        "",
        "| suite | videos | frames | detections | det/frame | coverage | detect p50 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for suite, row in agg["by_suite"].items():
        lines.append(
            f"| {suite} | {row['videos']} | {row['frames']} | {row['detections']} | "
            f"{row['detections_per_frame']} | {row['coverage']:.1%} | {row['detect_ms_p50']} |"
        )
    lines += [
        "",
        "## 3. 类别分布（COCO 预训练，仅作初始化检查）",
        "",
        "| class | detections |",
        "|---|---:|",
    ]
    for name, count in agg["classes"].items():
        lines.append(f"| {name} | {count} |")
    lines += [
        "",
        "## 4. 口径与限制",
        "",
        "- 关系谓词全部输出 `unknown`（`rgb_only_no_depth_or_object_pose`），只有 `target_visible` 是可见性陈述；",
        "- 轨迹为贪心 IoU 关联（ByteTrack 等价简化版），未做重识别；",
        "- COCO 权重未在 LIBERO 视角上微调，类别召回不代表最终能力，只用于打通数据契约；",
        "- 延迟为单帧串行推理，未做批处理/量化/TensorRT。",
        "",
    ]
    return "\n".join(lines)


def write_json(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
