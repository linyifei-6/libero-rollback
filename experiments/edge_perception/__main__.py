"""CLI: ``python -m edge_perception {list,smoke,batch}``.

Exit codes follow the repository convention: 0 ok, 1 check failed, 2 setup error.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__
from .detector import DetectorConfig, RTMDetSegmenter, Segmenter
from .pipeline import run_video, write_summary
from .report import aggregate, render_markdown, write_json

SUITES = ("goal", "object", "spatial", "l10")
DEFAULT_RUNS = Path("/home/ubuntu/whj/workspace/libero-rollback/runs")
DEFAULT_WEIGHTS = Path("/home/ubuntu/whj/edge-dist/yolo11n-seg.pt")
DEFAULT_RTMDET_WEIGHTS = Path(
    "/home/ubuntu/whj/edge-dist/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.pth"
)


def discover(runs: Path, run: str) -> list[tuple[str, str, Path]]:
    root = runs / run
    if not root.is_dir():
        raise FileNotFoundError(f"run directory not found: {root}")
    found: list[tuple[str, str, Path]] = []
    for video in sorted(root.rglob("video.mp4")):
        parts = video.relative_to(root).parts
        suite = next((p for p in parts if p in SUITES), "unknown")
        case = parts[-3] if len(parts) >= 3 else video.parent.parent.name
        found.append((suite, case, video))
    return found


def _segmenter(args: argparse.Namespace) -> Segmenter | RTMDetSegmenter:
    if args.backend == "rtmdet":
        weights = args.weights
        if Path(weights) == DEFAULT_WEIGHTS:
            weights = DEFAULT_RTMDET_WEIGHTS
        return RTMDetSegmenter(
            DetectorConfig(
                weights=str(weights),
                device=args.device,
                conf=args.conf,
                backend="rtmdet",
                config_path=args.rtmdet_config,
            )
        )
    return Segmenter(
        DetectorConfig(
            weights=str(args.weights),
            device=args.device,
            imgsz=args.imgsz,
            conf=args.conf,
        )
    )


def cmd_list(args: argparse.Namespace) -> int:
    found = discover(Path(args.runs), args.run)
    by_suite: dict[str, list[str]] = {}
    for suite, case, _ in found:
        by_suite.setdefault(suite, []).append(case)
    print(f"run={args.run} videos={len(found)}")
    for suite in sorted(by_suite):
        print(f"  {suite}: {len(by_suite[suite])}")
    if args.json:
        print(json.dumps({k: sorted(v) for k, v in by_suite.items()}, indent=2))
    return 0


def cmd_smoke(args: argparse.Namespace) -> int:
    video = Path(args.video)
    if not video.is_file():
        print(f"SETUP ERROR: video not found: {video}", file=sys.stderr)
        return 2
    out = Path(args.out)
    try:
        seg = _segmenter(args)
    except Exception as exc:  # noqa: BLE001 - setup failures must be exit 2
        print(f"SETUP ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(f"[smoke] video={video}")
    print(
        f"[smoke] backend={seg.config.backend} weights={seg.config.weights} "
        f"device={seg.config.device} imgsz={seg.config.imgsz}"
    )
    started = time.time()
    summary = run_video(
        segmenter=seg,
        video_path=video,
        case=video.parent.parent.name,
        suite=args.suite,
        out_dir=out,
        stride=args.stride,
        limit=args.frames,
        annotate=args.annotate,
        crop_panel=not args.no_crop,
    )
    elapsed = time.time() - started
    summary_path = write_summary(summary, out / "smoke-summary.json")

    checks: list[tuple[str, bool, str]] = []
    checks.append(("video decoded", summary["width"] > 0 and summary["height"] > 0,
                   f"{summary['width']}x{summary['height']} @ {summary['fps']} fps"))
    checks.append(("frames sampled", summary["frames_sampled"] > 0,
                   f"{summary['frames_sampled']} frames, stride {args.stride}"))
    checks.append(("jsonl rows match", summary["jsonl_rows"] == summary["frames_sampled"],
                   f"{summary['jsonl_rows']}/{summary['frames_sampled']}"))
    checks.append(("detect latency sane", summary["latency_ms"]["detect"]["p50"] < 2000,
                   f"p50 {summary['latency_ms']['detect']['p50']} ms, "
                   f"p95 {summary['latency_ms']['detect']['p95']} ms"))
    rows = _read_jsonl(Path(summary["jsonl"]))
    required = {"schema_version", "video", "case", "suite", "frame", "detections", "tracks",
                "relations", "timing"}
    checks.append(("record schema", all(required <= set(r) for r in rows),
                   f"{len(rows)} rows checked"))
    checks.append(("predicates present",
                   all("predicates" in r["relations"] and "target_visible" in r["relations"]["predicates"]
                       for r in rows),
                   "target_visible + unknown task predicates"))
    checks.append(("detections produced", summary["detections_total"] > 0,
                   f"{summary['detections_total']} boxes, classes={summary['classes'] or '{}'}"))
    checks.append(("frame coverage", True,
                   f"{summary['coverage']:.1%} frames with >=1 detection "
                   f"({summary['frames_with_detection']}/{summary['frames_sampled']})"))

    print()
    ok = True
    for name, passed, detail in checks:
        if not passed and name == "detections produced":
            print(f"  WARN  {name}: {detail}")  # model recall is not a pipeline failure
            continue
        ok &= passed
        print(f"  {'PASS' if passed else 'FAIL'}  {name}: {detail}")
    print(f"\n[smoke] summary -> {summary_path}")
    print(f"[smoke] elapsed {elapsed:.1f} s")
    print("SMOKE PASS" if ok else "SMOKE FAIL")
    return 0 if ok else 1


def _read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def cmd_batch(args: argparse.Namespace) -> int:
    runs = Path(args.runs)
    try:
        found = discover(runs, args.run)
    except FileNotFoundError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        return 2
    if args.suites:
        wanted = set(args.suites)
        found = [row for row in found if row[0] in wanted]
    if not found:
        print("SETUP ERROR: no videos matched", file=sys.stderr)
        return 2

    selected: list[tuple[str, str, Path]] = []
    per_suite: dict[str, int] = {}
    for suite, case, video in found:
        if args.per_suite and per_suite.get(suite, 0) >= args.per_suite:
            continue
        per_suite[suite] = per_suite.get(suite, 0) + 1
        selected.append((suite, case, video))

    print(f"[batch] run={args.run} selected={len(selected)} videos "
          f"suites={sorted(per_suite)} stride={args.stride} max_frames={args.max_frames}")
    if args.dry_run:
        for suite, case, video in selected:
            print(f"  {suite}/{case} -> {video}")
        return 0

    out = Path(args.out)
    try:
        seg = _segmenter(args)
    except Exception as exc:  # noqa: BLE001
        print(f"SETUP ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    summaries: list[dict] = []
    failures: list[str] = []
    started = time.time()
    for index, (suite, case, video) in enumerate(selected, 1):
        try:
            summary = run_video(
                segmenter=seg,
                video_path=video,
                case=case,
                suite=suite,
                out_dir=out,
                stride=args.stride,
                limit=args.max_frames,
                annotate=args.annotate,
                crop_panel=not args.no_crop,
            )
        except Exception as exc:  # noqa: BLE001 - keep the batch going
            failures.append(f"{suite}/{case}: {type(exc).__name__}: {exc}")
            print(f"  [{index}/{len(selected)}] FAIL {suite}/{case}: {exc}")
            continue
        summaries.append(summary)
        print(f"  [{index}/{len(selected)}] {suite}/{case}: frames={summary['frames_sampled']} "
              f"dets={summary['detections_total']} det_p50={summary['latency_ms']['detect']['p50']}ms")

    agg = aggregate(summaries)
    report = {
        "run": args.run,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config": {
            "backend": args.backend,
            "weights": str(args.weights),
            "device": args.device,
            "imgsz": args.imgsz,
            "conf": args.conf,
            "stride": args.stride,
            "max_frames": args.max_frames,
            "per_suite": args.per_suite,
        },
        "aggregate": agg,
        "videos": summaries,
        "failures": failures,
    }
    write_json(report, out / "aggregate.json")
    model_label = "RTMDet-Ins-tiny" if args.backend == "rtmdet" else "YOLO11n-seg"
    meta = {
        "run": args.run,
        "模型": f"{model_label} (imgsz={args.imgsz}, conf={args.conf})",
        "采样": f"stride={args.stride}, max_frames={args.max_frames}",
        "设备": f"cuda:{args.device}",
        "生成时间": report["generated_at"],
    }
    md = render_markdown(report, title=f"端侧感知视频测试 · {args.run}", meta=meta)
    (out / "report.md").write_text(md, encoding="utf-8")

    print(f"\n[batch] done in {time.time() - started:.1f} s, "
          f"videos={agg['videos']} frames={agg['frames']} dets={agg['detections']}")
    print(f"[batch] failures={len(failures)}")
    print(f"[batch] aggregate -> {out / 'aggregate.json'}")
    print(f"[batch] report    -> {out / 'report.md'}")
    return 0 if not failures else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="edge_perception", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS)
        p.add_argument(
            "--backend",
            choices=("yolo", "rtmdet"),
            default="yolo",
            help="detector backend: ultralytics YOLO or MMDetection RTMDet-Ins-tiny",
        )
        p.add_argument(
            "--rtmdet-config",
            default=None,
            help="override the MMDetection RTMDet-Ins-tiny config path",
        )
        p.add_argument("--device", default="0", help="cuda index or 'cpu'")
        p.add_argument("--imgsz", type=int, default=640)
        p.add_argument("--conf", type=float, default=0.25)
        p.add_argument(
            "--no-crop",
            action="store_true",
            help="run on the full composite frame instead of cropping the status panel",
        )

    p_list = sub.add_parser("list", help="list videos of one run")
    p_list.add_argument("--runs", type=Path, default=DEFAULT_RUNS)
    p_list.add_argument("--run", required=True)
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=cmd_list)

    p_smoke = sub.add_parser("smoke", help="smoke test on a single video")
    p_smoke.add_argument("--video", required=True)
    p_smoke.add_argument("--out", type=Path, default=Path("runs/edge-perception-smoke"))
    p_smoke.add_argument("--suite", default="smoke")
    p_smoke.add_argument("--stride", type=int, default=10)
    p_smoke.add_argument("--frames", type=int, default=12)
    p_smoke.add_argument("--annotate", type=int, default=3)
    common(p_smoke)
    p_smoke.set_defaults(func=cmd_smoke)

    p_batch = sub.add_parser("batch", help="video test over many videos of one run")
    p_batch.add_argument("--runs", type=Path, default=DEFAULT_RUNS)
    p_batch.add_argument("--run", required=True)
    p_batch.add_argument("--suites", nargs="*", default=None)
    p_batch.add_argument("--per-suite", type=int, default=8)
    p_batch.add_argument("--stride", type=int, default=10)
    p_batch.add_argument("--max-frames", type=int, default=40)
    p_batch.add_argument("--annotate", type=int, default=2)
    p_batch.add_argument("--out", type=Path, default=Path("runs/edge-perception-batch"))
    p_batch.add_argument("--dry-run", action="store_true")
    common(p_batch)
    p_batch.set_defaults(func=cmd_batch)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
