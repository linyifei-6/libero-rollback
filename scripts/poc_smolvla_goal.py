#!/usr/bin/env python
"""PoC: plain LIBERO-Goal loop with our SmolVLA adapter (no B-matrix runner).

Mirrors libero-compose's ``goal_single_smolvla.py``: per task, standard
``OffScreenRenderEnv`` + ``set_init_state(init_row)`` + 10 settle steps, then
the policy chunk is executed in ``replan``-sized slices until success or
``max_steps``.  Used to separate adapter/env issues from the rollback runner.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np

REPO = Path("/home/ubuntu/whj/workspace/libero-rollback")
WORK = Path("/home/ubuntu/whj/work")
sys.path.insert(0, str(REPO / "src"))
os.environ.setdefault("MUJOCO_GL", "egl")
os.environ.setdefault("LIBERO_CONFIG_PATH", str(WORK / "libero-config"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

DUMMY_ACTION = [0, 0, 0, 0, 0, 0, -1]
TASKS = [
    "open_the_middle_drawer_of_the_cabinet",
    "open_the_top_drawer_and_put_the_bowl_inside",
    "push_the_plate_to_the_front_of_the_stove",
    "put_the_bowl_on_the_plate",
    "put_the_bowl_on_the_stove",
    "put_the_bowl_on_top_of_the_cabinet",
    "put_the_cream_cheese_in_the_bowl",
    "put_the_wine_bottle_on_the_rack",
    "put_the_wine_bottle_on_top_of_the_cabinet",
    "turn_on_the_stove",
]


def main() -> int:
    from libero.libero.envs import OffScreenRenderEnv

    from libero_rollback.policies.smolvla import SmolVlaPolicy
    from libero_rollback.runtime.env import bootstrap_environment, load_init_row

    libero_home = str(WORK / "assets" / "LIBERO")
    bootstrap_environment(libero_home, "/tmp/poc_smolvla_cfg")
    base = Path(libero_home) / "libero" / "libero"
    bddl_dir = base / "bddl_files" / "libero_goal"
    init_dir = base / "init_files" / "libero_goal"
    checkpoint = str(WORK / "ckpt" / "smolvla-eval")

    policy = SmolVlaPolicy(checkpoint)
    wins = 0
    for idx, name in enumerate(TASKS):
        _, init_row = load_init_row(init_dir / f"{name}.pruned_init", 0, sys.executable)
        env = OffScreenRenderEnv(
            bddl_file_name=str(bddl_dir / f"{name}.bddl"),
            camera_heights=256,
            camera_widths=256,
            horizon=1600,
        )
        env.seed(0)
        env.reset()
        obs = env.set_init_state(init_row)
        if not isinstance(obs, dict):
            obs = env.env._get_observations()
        for _ in range(10):
            obs, _, done, _ = env.step(DUMMY_ACTION)
        policy.reset(0)
        prompt = name.replace("_", " ")
        queue: list[np.ndarray] = []
        steps = 0
        success = False
        while steps < 500:
            if not queue:
                queue.extend(np.asarray(policy.predict(obs, prompt))[:10])
            obs, _, done, _ = env.step(np.asarray(queue.pop(0)).tolist())
            steps += 1
            if env.check_success():
                success = True
                break
        wins += int(success)
        print(f"[{idx}] {name}: success={success} steps={steps}", flush=True)
        env.close()
    print(f"TOTAL {wins}/{len(TASKS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
