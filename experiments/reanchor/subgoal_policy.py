"""Test visually confirmed subgoal instructions during frozen policy handoff."""
from .call_log import CallLogError
from .memory import Frame
from .model import ModelUnavailable
from .patch_gate import PatchGatePolicy
from .tree import Status


class SubgoalPolicy(PatchGatePolicy):
    def reset_episode(self, seed):
        super().reset_episode(seed)
        self.repair_text = None
        self.repair_start = None
        self.repair_checked = False

    def _decision(self, reference, current, hypothesis=None):
        context = {"instruction": self.instruction, "current": 1}
        if hypothesis:
            context["hypothesis"] = {k: hypothesis[k] for k in ("entity", "relation")}
        try:
            return self.backend.inspect_relation(context, {0: reference.jpeg, 1: current.jpeg})
        except CallLogError:
            raise
        except ModelUnavailable as exc:
            self._event("detector_unavailable", error=str(exc))
            return None

    def _activate(self, reference, frame, first, verdict, first_step, obs):
        self.repair_text = verdict["repair_instruction"]
        self.repair_hypothesis = verdict
        self.achieved_reference = reference
        super()._activate(reference, frame, first, verdict, first_step, obs)

    def _tick_policy(self, context):
        if not self.repair_text or self.phase in {"skill", "route"}:
            return super()._tick_policy(context)
        if self.repair_start is None:
            self.queue.clear()
            self.repair_start = self.step
            self._event("subgoal_handoff", instruction=self.repair_text)
        used = self.step - self.repair_start
        # Never wait for another cloud observation every N actions. Give one
        # verification to the subgoal, then return to the original instruction.
        restored = False
        if used == 70 and not self.repair_checked:
            current = Frame.capture(self.step, context.obs, context.pose, self.last_action)
            verdict = self._decision(self.achieved_reference, current, self.repair_hypothesis)
            self.repair_checked = True
            restored = bool(verdict and verdict["decision"]=="intact" and
                            verdict["confidence"] >= self.detection.confidence)
            self._event("subgoal_check", decision=verdict["decision"] if verdict else "unavailable")
        if restored or used >= 140 or self.step - self.origin >= self.settings.repair_steps - self.settings.default_tail:
            self.repair_text = None
            self.queue.clear()
            self._event("resume_original", reason="visually_restored" if restored else "budget")
            return super()._tick_policy(context)
        context.action = self._base_action(context.obs, self.repair_text)
        return Status.RUNNING
