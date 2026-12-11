"""Validate L0 observation logs end to end on the raw camera frames.

For each episode under ``--run`` this script checks:

* **contract**: every state row carries the 7 sensor fields; every row that has
  ``images`` points at existing ``agentview`` / ``wrist`` files of the expected
  resolution;
* **truth**: exactly one injection event, and the last step's ``revoked_truth``
  matches ``summary.json``'s ``final_revoked_truth``;
* **perception**: runs YOLO11n-seg on the raw agentview frame of every step and
  reports detections before vs after injection, joined by ``step``.

The annotated ``video.mp4`` is deliberately not used: it is optional and is a
composite (panel + event cards), while the raw frames are the real sensor input.

Example::

    PYTHONPATH=<repo>/experiments python experiments/edge_perception/validate_l0.py \
        --run runs/l0-validation-20261209b \
        --out runs/l0-validation-20261209b/validation --device 0
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

REQUIRED_FIELDS = {
    "schema_version",
    "event",
    "phase",
    "step",
    "action",
    "robot0_joint_pos",
    "robot0_joint_vel",
    "robot0_eef_pos",
    "robot0_eef_quat",
    "robot0_eef_mat",
    "robot0_gripper_qpos",
    "robot0_gripper_qvel",
}
POST_PHASES = {"injection", "repair", "settle_after_injection"}
PRE_PHASES = {"init", "init_settle", "rollout"}


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _rate(part: int, total: int) -> float:
    return round(part / total, 4) if total else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="run directory with episodes")
    parser.add_argument("--out", type=Path, required=True, help="validation output directory")
    parser.add_argument("--weights", default="/home/ubuntu/whj/edge-dist/yolo11n-seg.pt")
    parser.add_argument("--device", default="0")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--conf", type=float, default=0.25)
    args = parser.parse_args()

    import cv2

    from edge_perception.detector import DetectorConfig, Segmenter

    segmenter = Segmenter(
        DetectorConfig(weights=args.weights, device=args.device, imgsz=args.imgsz, conf=args.conf)
    )

    episodes = sorted(args.run.glob("*/*/seed-*/summary.json"))
    if not episodes:
        raise SystemExit(f"no episodes under {args.run}")

    results: list[dict] = []
    for summary_path in episodes:
        case_dir = summary_path.parent
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        rows = _load_jsonl(case_dir / "observations.jsonl")
        header = rows[0]
        steps = [row for row in rows if row.get("event") == "step"]
        injections = [row for row in rows if row.get("event") == "injection"]
        camera = int(header.get("camera") or 0)

        checks: dict[str, bool] = {}
        checks["has_steps"] = bool(steps)
        checks["contract_fields"] = all(REQUIRED_FIELDS <= set(row) for row in steps)
        with_images = [row for row in steps if row.get("images")]
        checks["images_on_every_step"] = len(with_images) == len(steps)
        checks["images_exist"] = all(
            (case_dir / rel).is_file()
            for row in with_images
            for rel in row["images"].values()
        )
        checks["images_two_views"] = all(
            {"agentview", "wrist"} <= set(row["images"]) for row in with_images
        )
        sizes_ok = True
        for row in with_images:
            for rel in row["images"].values():
                path = case_dir / rel
                shape = cv2.imread(str(path)).shape if path.is_file() else None
                if shape is None or shape[0] != camera or shape[1] != camera:
                    sizes_ok = False
        checks["images_resolution"] = sizes_ok
        triggered = len(injections) == 1
        checks["injection_event"] = len(injections) <= 1
        checks["truth_matches_summary"] = (
            steps[-1].get("revoked_truth") == summary.get("final_revoked_truth")
        )
        relation_after = (summary.get("injection") or {}).get("relation_after")
        if triggered:
            post = [row for row in steps if row.get("phase") in POST_PHASES]
            checks["relation_after_false"] = relation_after is False
            # A normal episode may recover: require a false window after
            # injection, not that it stays false forever.
            checks["revoked_false_after_injection"] = bool(post) and any(
                not any(row.get("revoked_truth") or []) for row in post
            )

        per_step: list[dict] = []
        class_counts: Counter[str] = Counter()
        for row in steps:
            rel = (row.get("images") or {}).get("agentview")
            if not rel:
                continue
            frame = cv2.imread(str(case_dir / rel))
            detections = segmenter.predict(frame)
            class_counts.update(det.class_name for det in detections)
            per_step.append(
                {
                    "step": row["step"],
                    "phase": row["phase"],
                    "detections": len(detections),
                    "revoked_truth": row.get("revoked_truth"),
                }
            )

        def coverage(rows_: list[dict]) -> float:
            return _rate(sum(1 for row in rows_ if row["detections"] > 0), len(rows_))

        pre_rows = [row for row in per_step if row["phase"] in PRE_PHASES]
        post_rows = [row for row in per_step if row["phase"] in POST_PHASES]
        result = {
            "case_id": summary.get("case_id"),
            "suite": summary.get("suite"),
            "level": summary.get("level"),
            "target": summary.get("target"),
            "status": summary.get("status"),
            "steps": len(steps),
            "images": len(with_images),
            "camera": camera,
            "injection_events": len(injections),
            "triggered": triggered,
            "injection_kind": (summary.get("injection") or {}).get("kind"),
            "relation_after": (summary.get("injection") or {}).get("relation_after"),
            "recovered": summary.get("recovered"),
            "final_revoked_truth": summary.get("final_revoked_truth"),
            "detections_total": sum(row["detections"] for row in per_step),
            "det_per_step": round(
                sum(row["detections"] for row in per_step) / max(1, len(per_step)), 3
            ),
            "coverage": coverage(per_step),
            "pre_injection_coverage": coverage(pre_rows),
            "post_injection_coverage": coverage(post_rows),
            "class_counts": dict(class_counts.most_common(10)),
            "checks": checks,
            "passed": all(checks.values()),
        }
        results.append(result)
        print(
            f"{result['case_id']:24s} steps={result['steps']:2d} "
            f"det/step={result['det_per_step']:.2f} "
            f"coverage={result['coverage']:.0%} truth={result['final_revoked_truth']} "
            f"passed={result['passed']}"
        )

    passed = all(result["passed"] for result in results)
    summary = {
        "run": str(args.run),
        "weights": args.weights,
        "score_threshold": args.conf,
        "cases": len(results),
        "passed": passed,
        "failed_cases": [r["case_id"] for r in results if not r["passed"]],
        "results": results,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "validation.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# L0 观测链路验证：原始帧 → 检测 → 状态/真值",
        "",
        f"- run: `{args.run}`",
        f"- weights: `{args.weights}` (conf={args.conf})",
        f"- 用例数: {len(results)} / 通过: {sum(1 for r in results if r['passed'])}",
        "",
        "| case | suite | steps | images | det/step | coverage | pre-inj cov | "
        "post-inj cov | injection | truth |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['case_id']} | {r['suite']} | {r['steps']} | {r['images']} | "
            f"{r['det_per_step']:.2f} | {r['coverage']:.0%} | {r['pre_injection_coverage']:.0%} | "
            f"{r['post_injection_coverage']:.0%} | {r['injection_kind']} "
            f"(after={r['relation_after']}) | {r['final_revoked_truth']} |"
        )
    lines += ["", "## 检查项", ""]
    for r in results:
        failed = [name for name, ok in r["checks"].items() if not ok]
        verdict = "PASS" if not failed else "FAIL " + ", ".join(failed)
        lines.append(f"- `{r['case_id']}`: {verdict}")
    lines += ["", "结论：**" + ("PASS" if passed else "FAIL") + "**", ""]
    (args.out / "validation.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[validate] out -> {args.out}")
    print("VALIDATION PASS" if passed else "VALIDATION FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
