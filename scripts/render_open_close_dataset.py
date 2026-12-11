"""Render paired open/closed fixture images by scripting the joint state.

No policy success is required: for each cabinet/microwave fixture we set its
joint to the closed and open limits, render agentview, crop the fixture bbox
from the segmentation, and save an image pair labelled by the joint state.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np
from libero.libero.envs import OffScreenRenderEnv

SUITE_DIRS = {
    "goal": "libero_goal",
    "object": "libero_object",
    "spatial": "libero_spatial",
    "l10": "libero_10",
}


def fixture_joints(sim, prefix: str) -> list[tuple[int, float, float]]:
    joints = []
    for joint, name in enumerate(sim.model.joint_names):
        if prefix in str(name):
            address = int(sim.model.jnt_qposadr[joint])
            low, high = (float(v) for v in sim.model.jnt_range[joint])
            joints.append((address, low, high))
    return joints


def fixture_box(sim, prefix: str, height: int, width: int) -> list[int] | None:
    seg = np.asarray(
        sim.render(width=width, height=height, camera_name="agentview", segmentation=True)
    )[::-1]
    geom_body = np.asarray(sim.model.geom_bodyid)
    body_of_pixel = geom_body[np.clip(seg[..., 1], 0, len(geom_body) - 1)]
    fixture_ids = {
        index
        for index, name in enumerate(sim.model.body_names)
        if str(name).startswith(prefix)
    }
    mask = np.isin(body_of_pixel, list(fixture_ids))
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def crop(image: np.ndarray, box: list[int] | None, size: int = 160) -> np.ndarray:
    height, width = image.shape[:2]
    if box is None:
        return cv2.resize(image, (size, size))
    x1, y1, x2, y2 = box
    pad = max(x2 - x1, y2 - y1) // 4
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(width, x2 + pad), min(height, y2 + pad)
    patch = image[y1:y2, x1:x2]
    if patch.size == 0:
        return cv2.resize(image, (size, size))
    return cv2.resize(patch, (size, size))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--libero-home", default="/home/ubuntu/whj/work/assets/LIBERO")
    parser.add_argument("--variations", type=int, default=12)
    parser.add_argument("--crop", type=int, default=256)
    parser.add_argument("--camera", type=int, default=512)
    args = parser.parse_args()

    (args.out / "images").mkdir(parents=True, exist_ok=True)
    labels_path = args.out / "labels.csv"
    rows = []
    for case in args.cases:
        summary_paths = list(
            Path("runs/libero-40-metric-20261210").glob(f"*/{case}/seed-0/summary.json")
        )
        if not summary_paths:
            print(f"[open-close] skip {case}: no summary")
            continue
        summary = json.loads(summary_paths[0].read_text(encoding="utf-8"))
        bddl = (
            Path(args.libero_home)
            / "libero"
            / "libero"
            / "bddl_files"
            / SUITE_DIRS[summary["suite"]]
            / f"{summary['bddl_name']}.bddl"
        )
        env = OffScreenRenderEnv(
            bddl_file_name=str(bddl),
            camera_heights=args.camera,
            camera_widths=args.camera,
        )
        env.reset()
        sim = env.env.sim
        fixtures = []
        atoms = summary.get("goal_atoms") or []
        candidates = set()
        for atom in atoms:
            for argument in atom[1:]:
                if not isinstance(argument, str):
                    continue
                for prefix in ("wooden_cabinet_1", "white_cabinet_1", "microwave_1"):
                    if argument.startswith(prefix):
                        level = argument[len(prefix):].strip("_").replace("_region", "")
                        joint_prefix = f"{prefix}_{level}" if level else prefix
                        body_prefix = (
                            f"{prefix}_cabinet_{level}"
                            if level and "cabinet" in prefix
                            else prefix
                        )
                        candidates.add((joint_prefix, body_prefix))
                        break
        if not candidates:
            candidates = {
                ("wooden_cabinet_1", "wooden_cabinet_1"),
                ("white_cabinet_1", "white_cabinet_1"),
                ("microwave_1", "microwave_1"),
            }
        for joint_prefix, body_prefix in candidates:
            joints = fixture_joints(sim, joint_prefix)
            if joints:
                fixtures.append((joint_prefix, body_prefix, joints))
        if not fixtures:
            print(f"[open-close] skip {case}: no fixture joints")
            env.close()
            continue

        for variation in range(args.variations):
            # LIBERO exposes its init rows on the wrapped env; fall back to reset.
            try:
                init_states = env.env.init_states
                env.set_init_state(init_states[variation % len(init_states)])
            except Exception:
                env.reset()
            sim = env.env.sim
            for state, label in (("closed", 0), ("open", 1)):
                for joint_prefix, body_prefix, joints in fixtures:
                    for address, low, high in joints:
                        sim.data.qpos[address] = 0.0 if state == "closed" else low
                    sim.forward()
                image = np.asarray(
                    sim.render(width=args.camera, height=args.camera, camera_name="agentview")
                )[::-1]
                box = fixture_box(sim, fixtures[0][1], args.camera, args.camera)
                patch = crop(image, box, args.crop)
                filename = f"{case}-v{variation}-{state}.png"
                cv2.imwrite(str(args.out / "images" / filename), patch)
                rows.append(
                    {
                        "image": f"images/{filename}",
                        "case": case,
                        "fixture": fixtures[0][0],
                        "state": state,
                        "label": label,
                        "variation": variation,
                    }
                )
        env.close()
        print(f"[open-close] {case}: {len(rows)} rows so far")

    with labels_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "case", "fixture", "state", "label", "variation"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"[open-close] wrote {len(rows)} images -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
