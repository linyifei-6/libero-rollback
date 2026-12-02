#!/usr/bin/env python
"""PoC: run one LIBERO-Rollback C0 case with X-VLA via the *official* pipeline.

Goal: prove that the model + official I/O + official absolute control solves the
case when the loop is driven by ``LiberoEnv``-style stepping, then expose the
same loop for the rollback runner.  This deliberately does NOT use the
``libero_rollback.policies.xvla`` adapter.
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


def image(img: np.ndarray):
    import torch

    return torch.from_numpy(np.ascontiguousarray(img)).permute(2, 0, 1).unsqueeze(0).float() / 255.0


def batched(value):
    import torch

    return torch.from_numpy(np.asarray(value)).float().unsqueeze(0)


def main() -> int:
    import torch
    from libero_rollback.matrices import load_b_matrix
    from libero_rollback.runtime.env import bootstrap_environment, load_init_row

    libero_home = str(WORK / "assets" / "LIBERO")
    bootstrap_environment(libero_home, "/tmp/poc_xvla_cfg")

    from libero.libero.envs import OffScreenRenderEnv

    matrix = load_b_matrix(REPO / "dataset" / "matrices" / "libero-rollback" / "completion-rollback.csv")
    case = next(c for c in matrix.cases if c.case_id == "b-goal-t000-c0")
    print("case:", case.case_id, "|", case.instruction)

    _, init_row = load_init_row(case.init_path(libero_home), 0, sys.executable)
    env = OffScreenRenderEnv(
        bddl_file_name=str(case.bddl_path(libero_home)),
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
        assert not done

    # official absolute control
    for robot in env.robots:
        robot.controller.use_delta = False
    controller_mat = env.robots[0].controller.ee_ori_mat.copy()

    checkpoint = str(WORK / "ckpt" / "xvla-eval-official")
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.policies.xvla.modeling_xvla import XVLAPolicy
    from lerobot.policies.xvla.processor_xvla import LiberoProcessorStep
    from lerobot.processor.pipeline import PolicyProcessorPipeline

    policy = XVLAPolicy.from_pretrained(checkpoint).to("cuda").eval()
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)
    policy.reset()

    env_pre = PolicyProcessorPipeline(steps=[LiberoProcessorStep()])
    from lerobot.policies.xvla.processor_xvla import make_xvla_libero_pre_post_processors
    _, env_post = make_xvla_libero_pre_post_processors()
    pre, post = make_pre_post_processors(
        policy.config,
        checkpoint,
        preprocessor_overrides={
            "device_processor": {"device": "cuda"},
            "tokenizer_processor": {"max_length": 50},
        },
    )
    for st in pre.steps:
        if type(st).__name__ == "XVLAAddDomainIdProcessorStep":
            st.domain_id = 3

    success = False
    steps = 0
    while steps < 600:
        ref_obs = {
            "observation.images.image": image(obs["agentview_image"]),
            "observation.images.image2": image(obs["robot0_eye_in_hand_image"]),
            "observation.robot_state": {
                "eef": {
                    "pos": batched(obs["robot0_eef_pos"]),
                    "quat": batched(obs["robot0_eef_quat"]),
                    "mat": torch.from_numpy(env.robots[0].controller.ee_ori_mat).float().unsqueeze(0),
                },
                "gripper": {
                    "qpos": batched(obs["robot0_gripper_qpos"]),
                    "qvel": batched(obs.get("robot0_gripper_qvel", np.zeros(2))),
                },
                "joints": {
                    "pos": batched(obs["robot0_joint_pos"]),
                    "vel": batched(obs.get("robot0_joint_vel", np.zeros(7))),
                },
            },
            "task": [case.instruction],
        }
        batch = env_pre(ref_obs)
        batch = pre(batch)
        with torch.inference_mode():
            for _ in range(30):
                action = post(policy.select_action(batch))
                action = env_post({"action": action})["action"]
                action = action[0].detach().float().cpu().numpy()
                obs, _, done, _ = env.step(action)
                steps += 1
                if env.check_success():
                    success = True
                    break
        if success or done:
            break

    print(f"success={success} steps={steps}")
    env.close()
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
