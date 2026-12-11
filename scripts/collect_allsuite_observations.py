"""Collect pi0.5 natural trajectories + observation/ground-truth logs per suite.

This is the suite-generic counterpart of ``collect_l10_observations.sh``
(docs and reports: 2026-12-11-l10-training-porting-guide.md).  One row per
(suite, task, init row); every episode keeps the pre-injection action prefix,
both camera views, simulator labels and the injection record so the relation
heads can be trained and the events can be scored offline.

Work is sharded so several GPU processes can share one output root without
writing the same episode.  Each shard is one process; run it under ``nohup``
from the experiment host, e.g.

    python scripts/collect_allsuite_observations.py --gpu 4 --shard 0 --shards 8

Example: 3 new suites x 10 tasks x 7 rows + L10 x 6 new rows = 270 episodes.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

#: BDDL task ids per suite (L0 matrix tasks).  goal t030 uses ``both`` because
#: its goal has two atoms (bowl In drawer + drawer Open); the other tasks have a
#: single goal atom and use ``g``.  L10 uses ``both`` for the nine multi-atom
#: tasks and ``g`` for the book task.
GOAL_TASKS = ("000", "030", "075", "102", "132", "138", "151", "183", "229", "270")
GOAL_BOTH = {"030"}
OBJECT_TASKS = ("000", "032", "079", "100", "122", "127", "138", "170", "210", "235")
SPATIAL_TASKS = ("000", "029", "075", "101", "121", "127", "137", "168", "203", "244")
L10_TASKS = ("000", "033", "078", "133", "137", "145", "158", "193", "237")
L10_G = {"276"}

DEFAULT_ROWS = {
    # goal/object/spatial: train 40-42, dev 43, held-out 44-46
    "goal": (40, 41, 42, 43, 44, 45, 46),
    "object": (40, 41, 42, 43, 44, 45, 46),
    "spatial": (40, 41, 42, 43, 44, 45, 46),
    # L10: new layouts only (24-27 training pool, 37-38 held out)
    "l10": (24, 25, 26, 27, 37, 38),
}


def case_ids(suite: str) -> list[str]:
    if suite == "goal":
        return [f"b-goal-t{task}-{'both' if task in GOAL_BOTH else 'g'}-l0"
                for task in GOAL_TASKS]
    if suite == "object":
        return [f"b-object-t{task}-g-l0" for task in OBJECT_TASKS]
    if suite == "spatial":
        return [f"b-spatial-t{task}-g-l0" for task in SPATIAL_TASKS]
    if suite == "l10":
        cs = [f"b-l10-t{task}-both-l0" for task in L10_TASKS]
        cs.extend(f"b-l10-t{task}-g-l0" for task in L10_G)
        return cs
    raise SystemExit(f"unknown suite {suite!r}")


def work_items(rows: dict[str, tuple[int, ...]], suites: list[str]):
    for suite in suites:
        for case_id in case_ids(suite):
            for row in rows[suite]:
                yield suite, case_id, row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu", required=True)
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--run-dir", default="runs/2026-12-11-allsuite-coverage")
    parser.add_argument("--suites", default="goal,object,spatial,l10")
    parser.add_argument("--rows", default="",
                        help="optional per-suite override: 'l10=37,38;goal=44'")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.shards < 1 or not 0 <= args.shard < args.shards:
        raise SystemExit("invalid shard")

    rows = dict(DEFAULT_ROWS)
    for chunk in filter(None, args.rows.split(";")):
        suite, values = chunk.split("=", 1)
        rows[suite] = tuple(int(value) for value in values.split(","))
    suites = [item for item in args.suites.split(",") if item]

    run_dir = Path(args.run_dir)
    if not run_dir.is_absolute():
        run_dir = REPO / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    items = list(work_items(rows, suites))
    mine = [item for index, item in enumerate(items) if index % args.shards == args.shard]
    print(f"[collect] shard {args.shard}/{args.shards} gpu={args.gpu} "
          f"{len(mine)}/{len(items)} episodes", flush=True)
    if args.dry_run:
        for item in mine[:5]:
            print("  ", item)
        return 0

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
    exits = run_dir / f"exits-gpu{args.gpu}-s{args.shard}.csv"
    done = skipped = 0
    for suite, case_id, row in mine:
        output = run_dir / str(row)
        episode = output / suite / case_id / f"seed-{4000 + row}"
        if (episode / "summary.json").exists():
            skipped += 1
            continue
        log = run_dir / f"gpu{args.gpu}-s{args.shard}-{row}-{case_id}.log"
        command = [
            python, "-m", "reanchor", "--protocol", "AC", "--case", case_id,
            "--policy", "pi05", "--backend", "unknown", "--observation-trigger",
            "--record-prefix", "--dump-ground-truth", "--delay-steps", "100",
            "--init-row", str(row), "--seed", str(4000 + row), "--output", str(output),
        ]
        print(f"[collect] {suite} {case_id} row={row}", flush=True)
        with log.open("w", encoding="utf-8") as handle:
            code = subprocess.call(command, cwd=str(REPO), env=env, stdout=handle,
                                   stderr=subprocess.STDOUT)
        with exits.open("a", encoding="utf-8") as handle:
            handle.write(f"{suite},{case_id},{row},{code}\n")
        done += 1
    print(f"[collect] shard {args.shard} finished: ran={done} skipped={skipped}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
