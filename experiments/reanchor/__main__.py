"""Run an observation-driven recovery method as a policy in the existing evaluator."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from importlib import import_module
from pathlib import Path

from libero_rollback.matrices import load_b_matrix
from libero_rollback.policies import load_policy, native_replan
from libero_rollback.runner import RunConfig, _resolve_checkpoint, episode_directory, run_case
from libero_rollback.runtime.env import (
    bootstrap_environment,
    resolve_init_python,
    resolve_libero_home,
)
from libero_rollback.window_matrix import DEFAULT_B_MATRIX, DEFAULT_C_MATRIX, load_window_matrix
from libero_rollback.window_runner import WindowRunConfig, run_window_case

from .clearance_policy import ClearancePolicy
from .gated_policy import EligibilityGate
from .observed_policy import ObservedPolicy
from .execution import Settings
from .model import UnknownBackend, VisionBackend


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="frozen matrix case ID")
    parser.add_argument("--protocol", choices=["AC", "IE"], default="AC")
    parser.add_argument("--matrix", type=Path, help="override the selected protocol matrix")
    parser.add_argument("--backend", choices=["vlm", "unknown", "local", "camera"], default="vlm")
    parser.add_argument("--factory", help="local backend factory as module:function")
    parser.add_argument("--camera-atoms", type=Path, help="trained camera-atom checkpoint")
    parser.add_argument("--policy", required=True, help="frozen task policy; none for wiring smoke")
    parser.add_argument("--checkpoint")
    parser.add_argument("--workspace", help="optional frozen policy adapter workspace")
    parser.add_argument("--libero-home")
    parser.add_argument("--init-row", type=int, default=0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-steps", type=int, help="pre-injection horizon")
    parser.add_argument("--settings", type=Path, help="JSON overrides for controller Settings")
    parser.add_argument("--observation-trigger", action="store_true",
                        help="monitor observed relation states from step zero")
    parser.add_argument("--delay-steps", type=int, help="AC success-to-injection delay")
    parser.add_argument("--record-prefix", action="store_true", help="save AC observation history and injection state for paired replay")
    parser.add_argument("--dump-ground-truth", action="store_true", help="write simulator labels for offline training and scoring")
    parser.add_argument("--touch-checkpoint", type=Path, help="record observation-only precontact candidates")
    parser.add_argument("--use-touch-anchor", action="store_true", help="route to the first ranked precontact pose")
    parser.add_argument("--use-gripper-anchor", action="store_true",
                        help="route to the last observed pre-grasp pose for On/In losses")
    parser.add_argument("--monitor-c0", action="store_true", help="observe the full AC C0 post-injection window")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.delay_steps is not None and (args.protocol != "AC" or args.delay_steps < 0):
        parser.error("--delay-steps requires AC and a nonnegative delay")
    if args.protocol == "IE":
        matrix = load_window_matrix(args.matrix or DEFAULT_C_MATRIX)
        config_type, evaluate = WindowRunConfig, run_window_case
    else:
        matrix = load_b_matrix(args.matrix or DEFAULT_B_MATRIX)
        config_type, evaluate = RunConfig, run_case
    cases = {c.case_id: c for c in matrix.cases}
    if args.case not in cases:
        parser.error(f"unknown case {args.case!r}")
    case = cases[args.case]
    if args.record_prefix and args.protocol != "AC":
        parser.error("--record-prefix requires AC")
    if args.dump_ground_truth and not args.record_prefix:
        parser.error("--dump-ground-truth requires --record-prefix")
    if args.touch_checkpoint and (args.backend != "camera" or not args.observation_trigger):
        parser.error("--touch-checkpoint requires camera observation monitoring")
    if args.use_touch_anchor and not args.touch_checkpoint:
        parser.error("--use-touch-anchor requires --touch-checkpoint")
    if args.monitor_c0 and (args.protocol != "AC" or case.level != "C0"):
        parser.error("--monitor-c0 requires an AC C0 case")
    settings = Settings(**(json.loads(args.settings.read_text()) if args.settings else {}))
    if settings.repair_steps < 600:
        parser.error("benchmark repair window must be at least 600 steps")
    if args.backend == "vlm":
        try:
            model = VisionBackend.configured(
                local_settings=Path(__file__).resolve().parents[2]
                / "configs/reanchor-vlm.local.toml"
            )
        except ValueError as exc:
            parser.error(str(exc))
    elif args.backend == "local":
        if not args.factory or ":" not in args.factory:
            parser.error("--backend local requires --factory module:function")
        module, factory = args.factory.split(":", 1)
        model = getattr(import_module(module), factory)()
    elif args.backend == "camera":
        if args.camera_atoms is None:
            parser.error("--backend camera requires --camera-atoms")
        if not args.observation_trigger:
            parser.error("--backend camera requires --observation-trigger")
        from .camera_backend import CameraAtomBackend

        try:
            model = CameraAtomBackend(args.camera_atoms)
        except (FileNotFoundError, ImportError, RuntimeError, ValueError) as exc:
            parser.error(str(exc))
    else:
        model = UnknownBackend()
    root = resolve_libero_home(args.libero_home)
    config = config_type(
        init_row=args.init_row,
        seed=args.seed,
        max_steps=args.max_steps if args.max_steps is not None else config_type().max_steps,
        repair_window=settings.repair_steps,
        replan=1,
        video=args.video,
        **({"delay_steps": args.delay_steps} if args.delay_steps is not None else {}),
        **({"dump_observations": True, "dump_state": True} if args.record_prefix else {}),
        **({"dump_ground_truth": True} if args.dump_ground_truth else {}),
        stop_on_success=not args.monitor_c0,
        policy=args.policy,
        libero_home=str(root),
        libero_python=resolve_init_python(),
    )
    bootstrap_environment(root, args.output / "libero_config")
    base = load_policy(
        args.policy,
        checkpoint=_resolve_checkpoint(args.policy, args.checkpoint),
        workspace=args.workspace,
        suites=[case.suite],
    )
    episode = episode_directory(args.output, case, args.seed)
    episode.mkdir(parents=True, exist_ok=True)
    if isinstance(model, VisionBackend):
        model.call_log = episode / "api-calls.jsonl"
    with (episode / "reanchor.jsonl").open("x", encoding="utf-8") as log:

        def emit(event):
            log.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            log.flush()

        emit(
            dict(
                event="configuration",
                backend=args.backend,
                observation_trigger=args.observation_trigger,
                policy=args.policy,
                model=getattr(model, "model", None),
                checkpoint=getattr(model, "checkpoint", None),
                settings=asdict(settings),
            )
        )
        controller_type = ObservedPolicy if args.observation_trigger else ClearancePolicy
        controller = controller_type(
            base, model, settings=settings, chunk=native_replan(args.policy) or 5, emit=emit
        )
        if args.touch_checkpoint:
            from .touch_monitor import TouchMonitor
            controller.touch_monitor = TouchMonitor(args.touch_checkpoint)
            controller.use_touch_anchor = args.use_touch_anchor
        controller.use_gripper_anchor = args.use_gripper_anchor
        result = evaluate(
            case=case, config=config, policy=controller, output=args.output,
            evaluation_observer=None if args.observation_trigger else EligibilityGate(controller),
        )
    print(json.dumps({key: result.get(key) for key in ("case_id", "status", "steps", "error")}))
    return int(result.get("status") == "error")


if __name__ == "__main__":
    raise SystemExit(main())
