"""Render paired stove on/off images by scripting the button joint."""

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


def button_joint(sim) -> tuple[int, float, float] | None:
    for joint, name in enumerate(sim.model.joint_names):
        if "flat_stove_1_button" in str(name):
            address = int(sim.model.jnt_qposadr[joint])
            low, high = (float(v) for v in sim.model.jnt_range[joint])
            return address, low, high
    return None


def fixture_box(sim, prefix: str, height: int, width: int) -> list[int] | None:
    seg = np.asarray(
        sim.render(width=width, height=height, camera_name="agentview", segmentation=True)
    )[::-1]
    geom_body = np.asarray(sim.model.geom_bodyid)
    body_of_pixel = geom_body[np.clip(seg[..., 1], 0, len(geom_body) - 1)]
    ids = {
        index
        for index, name in enumerate(sim.model.body_names)
        if str(name).startswith(prefix)
    }
    mask = np.isin(body_of_pixel, list(ids))
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def crop(image: np.ndarray, box: list[int] | None, size: int = 160) -> np.ndarray:
    height, width = image.shape[:2]
    if box is None:
        return cv2.resize(image, (size, size))
    x1, y1, x2, y2 = [int(v) for v in box]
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
    parser.add_argument("--variations", type=int, default=24)
    parser.add_argument("--crop", type=int, default=256)
    parser.add_argument("--camera", type=int, default=512)
    args = parser.parse_args()

    (args.out / "images").mkdir(parents=True, exist_ok=True)
    rows = []
    for case in args.cases:
        summary_paths = list(
            Path("runs/libero-40-metric-20261210").glob(f"*/{case}/seed-0/summary.json")
        )
        if not summary_paths:
            print(f"[turnon] skip {case}: no summary")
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
        joint = button_joint(sim)
        if joint is None:
            print(f"[turnon] skip {case}: no stove button joint")
            env.close()
            continue
        address, low, high = joint
        for variation in range(args.variations):
            try:
                init_states = env.env.init_states
                env.set_init_state(init_states[variation % len(init_states)])
            except Exception:
                env.reset()
            sim = env.env.sim
            for state, label in (("off", 0), ("on", 1)):
                sim.data.qpos[address] = low if state == "on" else 0.0
                sim.forward()
                image = np.asarray(
                    sim.render(width=args.camera, height=args.camera, camera_name="agentview")
                )[::-1]
                box = fixture_box(sim, "flat_stove_1", args.camera, args.camera)
                if box is not None:
                    x1, y1, x2, y2 = box
                    width_px, height_px = x2 - x1, y2 - y1
                    box = [
                        x1,
                        y1,
                        x1 + 0.55 * width_px,
                        y1 + 0.45 * height_px,
                    ]
                patch = crop(image, box, args.crop)
                filename = f"{case}-v{variation}-{state}.png"
                cv2.imwrite(str(args.out / "images" / filename), patch)
                rows.append(
                    {
                        "image": f"images/{filename}",
                        "case": case,
                        "fixture": "flat_stove_1",
                        "state": state,
                        "label": label,
                        "variation": variation,
                    }
                )
        env.close()
        print(f"[turnon] {case}: {len(rows)} rows so far")

    with (args.out / "labels.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "case", "fixture", "state", "label", "variation"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"[turnon] wrote {len(rows)} images -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
