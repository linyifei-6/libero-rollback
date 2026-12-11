"""RTMDet-Ins-tiny probe on LIBERO frames (temporary mmcv-ops shim).

mmcv-lite 2.1.0 ships no ``mmcv._ext`` and OpenMMLab has no prebuilt mmcv for
cu124/torch2.6.  RTMDet-Ins inference needs one compiled op (``batched_nms``),
so this probe injects a torchvision-backed shim and stubs the rest of
``mmcv.ops`` so ``mmdet`` can be imported.  The network, weights and
pre/post-processing are untouched; NMS is equivalent greedy NMS.

This is a *probe*, not the production detector.  The production path should
either compile mmcv against cu124/torch2.6 or pin a torch version that has a
prebuilt mmcv wheel.

Usage:
    CUDA_DEVICE_ORDER=PCI_BUS_ID python rtmdet_probe.py --video <mp4> --frames 4
    CUDA_DEVICE_ORDER=PCI_BUS_ID python rtmdet_probe.py \
        --run b-vlajepa-libero-budget-20261124-1216 --per-suite 8 \
        --stride 10 --max-frames 40 --json-out /tmp/rtmdet.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import types
from pathlib import Path

import numpy as np

SUITES = ("goal", "object", "spatial", "l10")
DEFAULT_RUNS = Path("/home/ubuntu/whj/workspace/libero-rollback/runs")
DEFAULT_CHECKPOINT = Path(
    "/home/ubuntu/whj/edge-dist/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.pth"
)


class _Stub:
    """Placeholder for compiled ops that RTMDet inference never calls."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __call__(self, *args, **kwargs):
        raise NotImplementedError(f"mmcv compiled op not available: {self._name}")

    def __getattr__(self, attr: str) -> "_Stub":
        if attr.startswith("__"):
            raise AttributeError(attr)
        return _Stub(f"{self._name}.{attr}")


def install_mmcv_ops_shim() -> None:
    import mmcv  # noqa: F401 - must exist before overriding its submodule
    import torch
    import torchvision

    def nms(boxes, scores, iou_threshold, offset=0, score_threshold=0, max_num=-1):
        keep = torchvision.ops.nms(boxes, scores, iou_threshold)
        if score_threshold > 0:
            keep = keep[scores[keep] >= score_threshold]
        if max_num > 0:
            keep = keep[:max_num]
        return torch.cat([boxes[keep], scores[keep].unsqueeze(-1)], dim=-1), keep

    def batched_nms(boxes, scores, idxs, nms_cfg, class_agnostic=False):
        cfg = dict(nms_cfg or {})
        iou_threshold = float(cfg.get("iou_threshold", 0.5))
        if class_agnostic:
            keep = torchvision.ops.nms(boxes, scores, iou_threshold)
        else:
            keep = torchvision.ops.batched_nms(boxes, scores, idxs.to(torch.long), iou_threshold)
        return torch.cat([boxes[keep], scores[keep].unsqueeze(-1)], dim=-1), keep

    ops = types.ModuleType("mmcv.ops")

    def _ops_getattr(attr: str) -> _Stub:
        if attr.startswith("__"):
            raise AttributeError(attr)
        return _Stub(f"mmcv.ops.{attr}")

    ops.__getattr__ = _ops_getattr
    ops.nms = nms
    ops.batched_nms = batched_nms
    for name in (
        "RoIPool",
        "CornerPool",
        "DeformConv2d",
        "MaskedConv2d",
        "MultiScaleDeformableAttention",
        "nms_match",
        "point_sample",
        "rel_roi_point_to_rel_img_point",
        "sigmoid_focal_loss",
        "deform_conv2d",
    ):
        setattr(ops, name, _Stub(name))
    sys.modules["mmcv.ops"] = ops

    submodules = {
        "mmcv.ops.nms": {"nms": nms, "batched_nms": batched_nms},
        "mmcv.ops.roi_align": {"roi_align": torchvision.ops.roi_align},
        "mmcv.ops.carafe": {"CARAFEPack": _Stub("CARAFEPack")},
        "mmcv.ops.merge_cells": {
            "ConcatCell": _Stub("ConcatCell"),
            "GlobalPoolingCell": _Stub("GlobalPoolingCell"),
            "SumCell": _Stub("SumCell"),
        },
        "mmcv.ops.modulated_deform_conv": {
            "ModulatedDeformConv2d": _Stub("ModulatedDeformConv2d")
        },
    }
    for name, attrs in submodules.items():
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        sys.modules[name] = module

    # mmcv-lite omits ops re-exported through mmcv.cnn; mmdet imports them at
    # module scope even for models (RTMDet) that never execute them.
    import mmcv.cnn.bricks.transformer as _transformer

    for name in ("MultiScaleDeformableAttention",):
        if not hasattr(_transformer, name):
            setattr(_transformer, name, _Stub(name))


def discover(runs_root: Path, run: str) -> list[tuple[str, str, Path]]:
    root = runs_root / run
    if not root.is_dir():
        raise SystemExit(f"run directory not found: {root}")
    found: list[tuple[str, str, Path]] = []
    for video in sorted(root.rglob("video.mp4")):
        parts = video.relative_to(root).parts
        suite = next((p for p in parts if p in SUITES), "unknown")
        case = parts[-3] if len(parts) >= 3 else video.parent.parent.name
        found.append((suite, case, video))
    return found


def sample_frames(video: Path, stride: int, limit: int, crop_panel: bool):
    import cv2

    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise RuntimeError(f"cannot open video: {video}")
    index = 0
    taken = 0
    frames = []
    while taken < limit:
        ok, frame = capture.read()
        if not ok:
            break
        if index % stride == 0:
            if crop_panel:
                frame = frame[:513, :]
            frames.append(frame)
            taken += 1
        index += 1
    capture.release()
    return frames


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video")
    parser.add_argument("--run")
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--suites", nargs="*", default=None)
    parser.add_argument("--per-suite", type=int, default=8)
    parser.add_argument("--frames", type=int, default=4)
    parser.add_argument("--stride", type=int, default=10)
    parser.add_argument("--max-frames", type=int, default=40)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--score-thr", type=float, default=0.25)
    parser.add_argument("--no-crop", action="store_true")
    parser.add_argument("--config", default=None)
    parser.add_argument("--checkpoint", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()

    if not args.video and not args.run:
        parser.error("one of --video / --run is required")

    install_mmcv_ops_shim()

    import mmdet
    from mmdet.apis import inference_detector, init_detector

    config = args.config or str(
        Path(mmdet.__file__).parent / ".mim/configs/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.py"
    )
    model = init_detector(config, args.checkpoint, device=args.device)
    if "rcnn" in model.test_cfg:
        model.test_cfg.rcnn.score_thr = args.score_thr
    else:
        model.test_cfg.score_thr = args.score_thr
    names = (model.dataset_meta or {}).get("classes") or [f"class_{i}" for i in range(80)]

    videos: list[tuple[str, str, Path]] = []
    if args.run:
        videos = discover(args.runs_root, args.run)
        if args.suites:
            videos = [v for v in videos if v[0] in set(args.suites)]
        selected: list[tuple[str, str, Path]] = []
        per_suite: dict[str, int] = {}
        for suite, case, video in videos:
            if per_suite.get(suite, 0) >= args.per_suite:
                continue
            per_suite[suite] = per_suite.get(suite, 0) + 1
            selected.append((suite, case, video))
        videos = selected
    else:
        videos = [("probe", Path(args.video).parent.parent.name, Path(args.video))]

    print(f"[probe] config={config}")
    print(f"[probe] checkpoint={args.checkpoint} device={args.device} score_thr={args.score_thr}")
    print(f"[probe] videos={len(videos)}")

    all_latencies: list[float] = []
    per_video: list[dict] = []
    class_counts: dict[str, int] = {}
    for suite, case, video in videos:
        limit = args.frames if args.video else args.max_frames
        frames = sample_frames(video, args.stride, limit, not args.no_crop)
        latencies: list[float] = []
        detections = 0
        with_det = 0
        for frame in frames:
            started = time.perf_counter()
            result = inference_detector(model, frame)
            latencies.append((time.perf_counter() - started) * 1000)
            instances = result.pred_instances
            count = int(len(instances.bboxes))
            detections += count
            if count:
                with_det += 1
            for label in instances.labels.detach().cpu().numpy():
                name = names[int(label)]
                class_counts[name] = class_counts.get(name, 0) + 1
        all_latencies.extend(latencies)
        per_video.append(
            {
                "suite": suite,
                "case": case,
                "frames": len(frames),
                "detections": detections,
                "frames_with_detection": with_det,
                "detect_p50_ms": float(np.percentile(latencies, 50)) if latencies else None,
            }
        )
        print(
            f"  {suite}/{case}: frames={len(frames)} dets={detections} "
            f"coverage={with_det / max(1, len(frames)):.1%}"
        )

    frames_total = sum(v["frames"] for v in per_video)
    dets_total = sum(v["detections"] for v in per_video)
    det_frames = sum(v["frames_with_detection"] for v in per_video)
    summary = {
        "model": "RTMDet-Ins-tiny (COCO, mmdet 3.3.0 + mmcv-lite 2.1.0 + torchvision NMS shim)",
        "config": config,
        "checkpoint": args.checkpoint,
        "device": args.device,
        "score_thr": args.score_thr,
        "videos": len(per_video),
        "frames": frames_total,
        "detections": dets_total,
        "det_per_frame": round(dets_total / max(1, frames_total), 3),
        "coverage": round(det_frames / max(1, frames_total), 4),
        "detect_p50_ms": float(np.percentile(all_latencies, 50)) if all_latencies else None,
        "detect_p95_ms": float(np.percentile(all_latencies, 95)) if all_latencies else None,
        "class_counts": dict(sorted(class_counts.items(), key=lambda kv: -kv[1])[:15]),
        "per_video": per_video,
    }
    print(
        f"[probe] videos={summary['videos']} frames={frames_total} dets={dets_total} "
        f"det/frame={summary['det_per_frame']} coverage={summary['coverage']:.1%} "
        f"p50={summary['detect_p50_ms']:.1f}ms p95={summary['detect_p95_ms']:.1f}ms"
    )
    print(f"[probe] class_counts={summary['class_counts']}")
    if args.json_out:
        args.json_out.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        print(f"[probe] json -> {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
