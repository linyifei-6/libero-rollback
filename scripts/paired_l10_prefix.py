"""Compare recovery controllers after replaying an identical recorded action prefix."""

import argparse
import json
from pathlib import Path

import numpy as np

from libero_rollback.matrices import load_b_matrix
from libero_rollback.policies import load_policy, native_replan
from libero_rollback.runner import RunConfig, _resolve_checkpoint, episode_directory, run_case
from libero_rollback.runtime.env import bootstrap_environment, resolve_init_python, resolve_libero_home
from libero_rollback.window_matrix import DEFAULT_B_MATRIX
from reanchor.camera_backend import CameraAtomBackend
from reanchor.execution import Settings
from reanchor.observed_policy import ObservedPolicy
from reanchor.touch_monitor import TouchMonitor


def load_prefix(episode):
    summary = json.loads((episode / "summary.json").read_text())
    injection = summary.get("injection_step")
    if not summary.get("case_valid") or injection is None:
        raise ValueError("source episode must contain a valid injection")
    actions = {}
    with (episode / "observations.jsonl").open() as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("event") == "step" and row.get("phase") == "rollout" and row["step"] <= injection:
                actions[row["step"]] = row["action"]
    if set(actions) != set(range(1, injection + 1)):
        raise ValueError("source prefix is missing one or more control actions")
    return summary, np.asarray([actions[step] for step in range(1, injection + 1)], dtype=float)


def oracle_contact_steps(episode, goal_atoms):
    history = []
    with (episode / "ground_truth.jsonl").open() as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("event") == "step" and row.get("phase") == "rollout":
                history.append(row)
    anchors = {}
    for atom in goal_atoms:
        relation = " ".join(atom)
        if atom[0] not in ("turnon", "on", "in"):
            continue
        object_name = (atom[1] + "_button" if atom[0] == "turnon"
                       else atom[1] + "_main")
        first_true = next((row["step"] for row in history
                           if any(tuple(label["atom"]) == tuple(atom) and label["truth"]
                                  for label in row.get("atoms", []))), None)
        contact_limit = (first_true + 5 if atom[0] == "turnon" and first_true is not None
                         else first_true)
        contacts = [row["step"] for row in history
                    if contact_limit is not None and row["step"] < contact_limit
                    and row.get("grasp_truth", {}).get(object_name)]
        onsets = [step for step in contacts if step - 1 not in contacts]
        if onsets:
            anchors[relation] = max(1, onsets[-1] - 10)
    return anchors


class PrefixReplayPolicy:
    control_mode = "relative"

    def __init__(self, controller, actions, source):
        self.controller = controller
        self.actions = actions
        self.source = str(source)
        self.index = 0
        self.review_video = None
        self.review_step = 0
        self.video_controller_label = "recorded prefix"
        self.metadata = dict(controller.metadata, prefix_replay=self.source,
                             prefix_steps=len(actions))

    def reset_episode(self, seed):
        self.index = 0
        self.review_step = 0
        self.video_controller_label = "recorded prefix"
        self.controller.reset_episode(seed)

    def configure_goal_order(self, goal_atoms):
        self.controller.configure_goal_order(goal_atoms)

    def predict_chunk(self, obs, instruction):
        proposed = np.asarray(self.controller.predict_chunk(obs, instruction), dtype=float)
        if self.review_video is not None:
            self.review_video.observe(self.review_step, obs,
                                      injected=self.index >= len(self.actions))
            self.review_step += 1
        if self.index >= len(self.actions):
            self.video_controller_label = (
                "reanchor Cartesian route" if self.controller.phase == "route"
                else "frozen pi05 after handoff" if self.controller.phase == "final"
                else "frozen pi05 via reanchor"
            )
            return proposed
        replayed = self.actions[self.index]
        self.controller.last_action = replayed.tolist()
        self.video_controller_label = "recorded prefix"
        self.index += 1
        return replayed[None, :]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True,
                        help="episode directory containing a valid injection")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--camera-atoms", type=Path, required=True)
    parser.add_argument("--anchor", choices=("start", "touch", "gripper", "oracle"), required=True)
    parser.add_argument("--touch-checkpoint", type=Path)
    parser.add_argument("--policy", default="pi05")
    parser.add_argument("--record-video", action="store_true",
                        help="record the paired replay to video.mp4")
    args = parser.parse_args()
    source, actions = load_prefix(args.source)
    matrix = load_b_matrix(DEFAULT_B_MATRIX)
    case = next(item for item in matrix.cases if item.case_id == source["case_id"])
    output_episode = episode_directory(args.output, case, source["seed"])
    output_episode.mkdir(parents=True, exist_ok=True)
    root = resolve_libero_home(None)
    bootstrap_environment(root, args.output / "libero_config")
    base = load_policy(args.policy, checkpoint=_resolve_checkpoint(args.policy, None),
                       workspace=None, suites=[case.suite])
    backend = CameraAtomBackend(args.camera_atoms)
    review_video = None
    with (output_episode / "reanchor.jsonl").open("x") as handle:
        events = []
        def emit(event):
            events.append(event)
            handle.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            handle.flush()
            if review_video is not None:
                review_video.event(event)

        controller = ObservedPolicy(base, backend, settings=Settings(),
                                    chunk=native_replan(args.policy) or 5, emit=emit)
        if args.anchor == "touch":
            if not args.touch_checkpoint:
                parser.error("--anchor touch requires --touch-checkpoint")
            controller.touch_monitor = TouchMonitor(args.touch_checkpoint)
            controller.use_touch_anchor = True
        controller.use_gripper_anchor = args.anchor == "gripper"
        if args.anchor == "oracle":
            controller.oracle_anchor_steps = oracle_contact_steps(args.source, source["goal_atoms"])
        policy = PrefixReplayPolicy(controller, actions, args.source)
        if args.record_video:
            from reanchor.review_video import ReviewVideo
            review_video = ReviewVideo(output_episode / "review-video", case.case_id,
                                       source["instruction"])
            policy.review_video = review_video
        config = RunConfig(init_row=source["init_row"], seed=source["seed"],
                           max_steps=source["config"]["max_steps"],
                           delay_steps=source["config"]["delay_steps"],
                           replan=1, repair_window=600, video=args.record_video,
                           policy=args.policy, libero_home=str(root),
                           libero_python=resolve_init_python(), dump_state=True)
        try:
            result = run_case(case=case, config=config, policy=policy, output=args.output)
        finally:
            if review_video is not None:
                review_video.close("completed")
    matched_step = result.get("injection_step") == source["injection_step"]
    source_meta = json.loads((args.source / "state/injection.json").read_text())
    target_meta = json.loads((output_episode / "state/injection.json").read_text()) if matched_step else {}
    matched_state = target_meta.get("sim_state_sha256") == source_meta["sim_state_sha256"]
    selected = next((event for event in events if event.get("event") == "selected"), None)
    result_path = output_episode / "paired-verification.json"
    result_path.write_text(json.dumps(dict(source=str(args.source), anchor=args.anchor,
                                           source_injection=source["injection_step"],
                                           replay_injection=result.get("injection_step"),
                                           injection_step_match=matched_step,
                                           injection_state_match=matched_state,
                                           oracle_anchor_steps=getattr(controller, "oracle_anchor_steps", None),
                                           selected=selected,
                                           recovered=result.get("recovered")), indent=2))
    print(result_path.read_text())
    if not matched_step or not matched_state:
        raise RuntimeError("paired prefix did not reproduce the same injection state")


if __name__ == "__main__":
    main()
