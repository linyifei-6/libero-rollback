"""One observation in, one physical action out. The evaluator owns episode scoring."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from time import monotonic

import numpy as np

from libero_rollback.runner import DUMMY_ACTION, _predict_chunk, _reset_policy

from .call_log import CallLogError
from .execution import Settings, budget, pose_error, servo
from .memory import SENSOR_FIELDS, Frame, Memory, Pose
from .model import ModelBackend, ModelUnavailable, unknown, validate
from .skills import SKILLS
from .tree import FunctionNode, ReactiveSequence, Status


@dataclass
class ActionContext:
    obs: Mapping
    pose: Pose
    action: list[float] | None = None


class ReAnchorPolicy:
    control_mode = "relative"

    def __init__(self, base, backend: ModelBackend, *, settings=None, chunk=5, emit=None):
        if getattr(base, "control_mode", "relative") != "relative":
            raise ValueError("ReAnchor's motion adapter requires a relative OSC policy")
        self.base, self.backend = base, backend
        self.settings = settings or Settings()
        self.chunk = max(1, chunk)
        self.emit = emit if emit is not None else lambda event: None
        self.metadata = {
            "method": "reanchor",
            "backend": type(backend).__name__,
            "base": getattr(base, "metadata", None),
        }
        self.tree = ReactiveSequence(
            FunctionNode("budget_guard", self._tick_budget),
            FunctionNode("stagnation_guard", self._tick_progress),
            FunctionNode("conditional_skill", self._tick_skill),
            FunctionNode("anchor_motion", self._tick_route),
            FunctionNode("frozen_policy_handoff", self._tick_policy),
        )

    def reset_episode(self, seed):
        self.seed = seed
        self.memory = Memory(self.settings.threshold)
        self.step = 0
        self.phase = "monitor"
        self.loss = None
        self.origin = None
        self.target = None
        self.skill = None
        self.switched = False
        self.queue = deque()
        self.last_action = None
        self.reading = unknown()
        self._reset_base()

    def _reset_base(self):
        self.queue.clear()
        if self.base is not None:
            _reset_policy(self.base, self.seed)

    def _event(self, event, **values):
        self.emit(dict(step=self.step, event=event, **values))

    def _base_action(self, obs, instruction):
        if self.base is None:
            return DUMMY_ACTION
        if not self.queue:
            actions = np.asarray(_predict_chunk(self.base, obs, instruction), dtype=float)
            if actions.ndim != 2 or actions.shape[1] != 7 or not len(actions):
                raise ValueError("invalid frozen-policy action chunk")
            self.queue.extend(actions[: self.chunk])
        return self.queue.popleft()

    def _infer(self, method, ids, context, candidates=()):
        frames = [self.memory.frames[i] for i in sorted(set(ids))]
        images = {f.step: f.jpeg for f in frames}
        context.update(
            instruction=self.instruction,
            current=self.step,
            frames=[f.metadata() for f in frames],
            memory=self.memory.summary(),
        )
        start = monotonic()
        try:
            raw = getattr(self.backend, method)(context, images)
            return validate(method, raw, images, candidates)
        except CallLogError:
            raise
        except Exception as exc:
            values = dict(method=method, error=type(exc).__name__)
            if isinstance(exc, ModelUnavailable):
                values["detail"] = str(exc)
            self._event("abstention", **values)
            return unknown() if method == "observe" else None
        finally:
            self._event("inference", method=method, seconds=monotonic() - start)

    def _observation(self, obs, pose):
        memory = self.memory
        memory.frames[self.step] = Frame.capture(self.step, obs, pose, self.last_action)
        recent = list(memory.frames)[-4:]
        ids = [0, *recent]
        if self.target:
            ids.append(self.target.step)
        data = self._infer(
            "observe", ids, {"active_target": self.target.step if self.target else None}
        )
        memory.update(data, self.step, record_interactions=self.phase == "monitor")
        self._event("observation", relations=data["relations"], interactions=data["interactions"])
        return data

    def _budget(self, pose):
        used = self.step - self.origin if self.origin is not None else 0
        return budget(pose, self.memory, max(0, self.settings.repair_steps - used), self.settings)

    def _handoff(self, reason):
        self.phase = "continue"
        self.skill = None
        self._reset_base()
        self._event("handoff", reason=reason, target=self.target.step if self.target else None)

    def _route(self, frame, clear):
        self.target = frame
        self.phase = "route"
        self.clear = clear
        self.best_error = float("inf")
        self.progress_at = self.step
        self._reset_base()
        self._event("route", target=frame.step)

    def _fallback(self, reason):
        if self.switched or (self.target is not None and self.target.step == 0):
            self._handoff(reason)
            self.phase = "final"
            return
        self.switched = True
        self.skill = None
        self._event("fallback", reason=reason)
        self._route(self.memory.frames[0], None)

    def _select(self, pose):
        rel = self.memory.relations[self.loss]
        candidates = self.memory.candidates(rel)
        allowance = self._budget(pose)
        ids = [self.step, rel.last_true, *(f.step for f in candidates.values())]
        context = dict(
            lost=self.loss,
            entities=rel.entities,
            candidates={k: v.step for k, v in candidates.items()},
            budget=allowance,
            skills={name: spec.kind for name, spec in SKILLS.items()},
            containers=self.reading["containers"],
        )
        proposal = self._infer("propose", ids, context, candidates)
        if allowance["local"] <= 0:
            self._fallback("reserve")
            return
        if proposal is None or proposal["confidence"] < self.settings.threshold:
            return
        eligible = [
            name
            for name in proposal["ranking"]
            if name in proposal["clear"] and (name == "Start" or allowance["local"] > 0)
        ]
        if not proposal["ranking"]:
            return
        if not eligible:
            self._fallback("no_eligible_anchor")
            return
        name = eligible[0]
        self._event(
            "selected",
            candidate=name,
            ranking=proposal["ranking"],
            evidence=proposal["evidence"],
            budget=allowance,
        )
        self._route(candidates[name], True)
        skill = proposal["skill"]
        if (
            skill
            and allowance["local"] > 0
            and SKILLS[skill["name"]].can_start(skill["target"], self.loss, self.reading)
        ):
            self.skill = skill
            self.phase = "skill"
            self.skill_start = self.step
            self._event("skill_started", **skill)

    def _review(self, pose):
        if self.loss is None:
            for name in sorted(self.memory.relations):
                rel = self.memory.relations[name]
                if rel.misses >= self.settings.confirmations:
                    self.loss = name
                    self.origin = self.step - (rel.misses - 1) * self.settings.cadence
                    self.phase = "confirm"
                    self._event("suspected_rollback", relation=name)
                    return
            return
        rel = self.memory.relations[self.loss]
        if rel.state == "true":
            self._event("relation_restored", relation=self.loss, phase=self.phase)
            if self.phase != "confirm":
                self._reset_base()
            self.loss = self.origin = self.target = self.skill = None
            self.phase, self.switched = "monitor", False
        elif self.phase == "confirm" and rel.misses >= self.settings.confirmations:
            self._select(pose)
        elif self.phase == "route":
            self.clear = self.reading["route_clear"]

    def _tick_budget(self, context):
        allowance = self._budget(context.pose) if self.loss else None
        if allowance and self.phase not in ("final", "confirm") and not allowance["local"]:
            if self.target and self.target.step != 0 and not self.switched:
                self._fallback("reserve")
        if allowance and not allowance["remaining"] and self.phase != "final":
            self._handoff("budget_exhausted")
            self.phase = "final"
        return Status.SUCCESS

    def _tick_progress(self, context):
        pose = context.pose
        if self.phase == "continue" and self.target.step != 0:
            motion = pose_error(pose, self.progress_pose)
            finger_motion = np.linalg.norm(np.subtract(pose.fingers, self.progress_pose.fingers))
            if motion[0] >= 0.01 or motion[1] >= 0.10 or finger_motion >= 0.005:
                self.progress_at, self.progress_pose = self.step, pose
            elif self.step - self.progress_at >= self.settings.stall_steps:
                self._fallback("policy_stalled")
        return Status.SUCCESS

    def _tick_skill(self, context):
        if self.phase != "skill":
            return Status.SUCCESS
        spec = SKILLS[self.skill["name"]]
        status = spec.verified(self.skill["target"], self.reading)
        if status is True:
            self._event("skill_verified", **self.skill)
            self.skill = None
            self._route(self.target, None)
            return Status.SUCCESS
        allowance = self._budget(context.pose)
        if (
            status is None
            or self.step - self.skill_start >= self.settings.skill_limit
            or not allowance["local"]
        ):
            self._fallback("skill_unverified")
            return Status.SUCCESS
        context.action = self._base_action(context.obs, spec.instruction(self.skill["target"]))
        return Status.RUNNING

    def _tick_route(self, context):
        if self.phase != "route":
            return Status.SUCCESS
        pose = context.pose
        linear, angular, joints = pose_error(pose, self.target.pose)
        if linear < 0.012 and angular < 0.14 and joints < 0.35:
            self._handoff("reached")
            self.progress_pose, self.progress_at = pose, self.step
            return Status.SUCCESS
        if self.clear is False or self.reading["empty_gripper"] is False:
            self._fallback("blocked")
        elif self.step - self.progress_at >= self.settings.stall_steps:
            self._fallback("stalled")
        elif self.clear is True and self.reading["empty_gripper"] is True:
            error = linear + 0.1 * angular + 0.05 * joints
            if error < self.best_error - 0.002:
                self.best_error, self.progress_at = error, self.step
            context.action = servo(pose, self.target.pose).tolist()
            return Status.RUNNING
        if self.phase == "route":
            grip = self.last_action[-1] if self.last_action else -1.0
            context.action = [0.0] * 6 + [grip]
            return Status.RUNNING
        return Status.SUCCESS

    def _tick_policy(self, context):
        context.action = self._base_action(context.obs, self.instruction)
        return Status.RUNNING

    def _action(self, obs, pose):
        context = ActionContext(obs=obs, pose=pose)
        status = self.tree.tick(context)
        if status is not Status.RUNNING or context.action is None:
            raise RuntimeError(f"behavior tree did not produce an action: {status.value}")
        return context.action

    def predict_chunk(self, obs, instruction):
        self.instruction = instruction
        obs = {k: obs[k] for k in SENSOR_FIELDS if k in obs}
        pose = Pose.read(obs)
        sampled = self.step % self.settings.cadence == 0
        if sampled:
            self.reading = self._observation(obs, pose)
            self._review(pose)
        action = np.asarray(self._action(obs, pose), dtype=float)
        if action.shape != (7,) or not np.isfinite(action).all():
            raise ValueError("invalid control action")
        self.last_action = action.tolist()
        self.step += 1
        return action[None, :]
