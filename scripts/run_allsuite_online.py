"""Run the ReAnchor observation-driven recovery framework on the four suites.

Each L0 case is executed online on a fresh layout with the frozen pi0.5 policy
and the trained camera-atom backend.  ``--control`` runs the same cases with an
``unknown`` observation backend (never confirmed) so the effect of the relation
model + recovery framework can be reported as a paired A/B, not as a single
success story.

Shards run one process each; ``--c0`` adds the per-suite C0 no-injection control
that must *not* alarm after the task succeeds.

Usage on the experiment host (GPU 4/5/6):

    python scripts/run_allsuite_online.py --shard 0 --shards 6 --row 47 \
        --checkpoint runs/2026-12-11-allsuite-atoms/camera_atoms.pt
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

GOAL_TASKS = ("000", "030", "075", "102", "132", "138", "151", "183", "229", "270")
GOAL_BOTH = {"030"}
OBJECT_TASKS = ("000", "032", "079", "100", "122", "127", "138", "170", "210", "235")
SPATIAL_TASKS = ("000", "029", "075", "101", "121", "127", "137", "168", "203", "244")
L10_TASKS = ("000", "033", "078", "133", "137", "145", "158", "193", "237")
L10_G = {"276"}


def case_ids(suite: str) -> list[str]:
    if suite == "goal":
        return [f"b-goal-t{task}-{'both' if task in GOAL_BOTH else 'g'}-l0"
                for task in GOAL_TASKS]
    if suite == "object":
        return [f"b-object-t{task}-g-l0" for task in OBJECT_TASKS]
    if suite == "spatial":
        return [f"b-spatial-t{task}-g-l0" for task in SPATIAL_TASKS]
    if suite == "l10":
        cases = [f"b-l10-t{task}-both-l0" for task in L10_TASKS]
        cases.extend(f"b-l10-t{task}-g-l0" for task in L10_G)
        return cases
    raise SystemExit(f"unknown suite {suite!r}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--gpu", default="4")
    parser.add_argument("--row", type=int, default=47)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--run-dir", default="runs/2026-12-11-allsuite-online")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--touch-checkpoint", default="runs/2026-12-11-round1/touch.pt")
    parser.add_argument("--suites", default="goal,object,spatial,l10")
    parser.add_argument("--control", action="store_true",
                        help="unknown backend (never confirmed) as the A/B baseline")
    parser.add_argument("--gripper-anchor", action="store_true",
                        help="route On/In losses to the last observed pre-grasp pose")
    parser.add_argument("--c0", action="store_true", help="run per-suite C0 controls")
    parser.add_argument("--no-video", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    suites = [item for item in args.suites.split(",") if item]
    seed = args.seed or (4000 + args.row)
    if args.c0:
        items = [(suite, f"b-{suite}-t000-c0") for suite in suites]
    else:
        items = [(suite, case_id) for suite in suites for case_id in case_ids(suite)]
    mine = [item for index, item in enumerate(items) if index % args.shards == args.shard]
    print(f"[online] shard {args.shard}/{args.shards} gpu={args.gpu} "
          f"{len(mine)}/{len(items)} episodes", flush=True)
    if args.dry_run:
        for item in mine:
            print("  ", item)
        return 0

    run_dir = Path(args.run_dir)
    if not run_dir.is_absolute():
        run_dir = REPO / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path("/home/ubuntu/whj/work")
    env = dict(os.environ)
    env.update({
        "LIBERO_HOME": str(work_dir / "assets/LIBERO"),
        "PI05_CHECKPOINT": str(work_dir / "ckpt/pi05_libero"),
        "MUJOCO_GL": "egl",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "NO_ALBUMENTATIONS_UPDATE": "1",
        "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
        "CUDA_VISIBLE_DEVICES": str(args.gpu),
        "XLA_PYTHON_CLIENT_ALLOCATOR": "platform",
        "XLA_FLAGS": "--xla_gpu_deterministic_ops",
        "PYTHONPATH": f"{REPO / 'experiments'}:{REPO / 'src'}:{work_dir / 'assets/LIBERO'}",
    })
    python = str(work_dir / "venvs/openpi/.venv/bin/python")
    output = run_dir / str(args.row)
    tag = "control" if args.control else "camera"
    if args.gripper_anchor:
        tag += "-grip"
    if args.c0:
        tag += "-c0"
    exits = run_dir / f"exits-gpu{args.gpu}-s{args.shard}-{tag}.csv"
    for suite, case_id in mine:
        episode = output / suite / case_id / f"seed-{seed}"
        if (episode / "summary.json").exists():
            continue
        log = run_dir / f"gpu{args.gpu}-s{args.shard}-{tag}-{case_id}.log"
        command = [
            python, "-m", "reanchor", "--protocol", "AC", "--case", case_id,
            "--policy", "pi05", "--observation-trigger", "--record-prefix",
            "--dump-ground-truth", "--delay-steps", "100",
            "--init-row", str(args.row), "--seed", str(seed),
            "--output", str(output),
        ]
        if not args.no_video:
            command.append("--video")
        if args.gripper_anchor:
            command.append("--use-gripper-anchor")
        if args.control:
            command.extend(["--backend", "unknown"])
        else:
            command.extend(["--backend", "camera",
                            "--camera-atoms", str(args.checkpoint)])
            # t000 of L10 has a contact-anchor model; every other task falls back
            # to Start, which is reported separately instead of being hidden.
            if suite == "l10" and case_id.startswith("b-l10-t000"):
                command.extend(["--touch-checkpoint", str(args.touch_checkpoint),
                                "--use-touch-anchor"])
        print(f"[online] {tag} {case_id}", flush=True)
        with log.open("w", encoding="utf-8") as handle:
            code = subprocess.call(command, cwd=str(REPO), env=env, stdout=handle,
                                   stderr=subprocess.STDOUT)
        with exits.open("a", encoding="utf-8") as handle:
            handle.write(f"{suite},{case_id},{code}\n")
    print(f"[online] shard {args.shard} {tag} finished", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
