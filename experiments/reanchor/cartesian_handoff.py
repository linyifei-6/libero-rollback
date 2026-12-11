"""Cheap screening, relation-specific confirmation and Cartesian anchor handoff."""
from .execution import pose_error
from .gated_policy import GatedPolicy
from .subgoal_policy import SubgoalPolicy
from .tree import Status


class CartesianHandoffPolicy(SubgoalPolicy):
    def _decision(self, reference, current, hypothesis=None):
        if hypothesis is None:
            return GatedPolicy._decision(self, reference, current)
        return super()._decision(reference, current, hypothesis)

    def _route(self, frame, clear):
        super()._route(frame, clear)
        self.route_started = self.step

    def _tick_route(self, context):
        if self.phase != "route":
            return Status.SUCCESS
        linear, angular, joints = pose_error(context.pose, self.target.pose)
        if self.step == self.route_started or (self.step-self.route_started) % 10 == 0:
            self._event("route_error", target=self.target.step, metres=round(linear,4),
                        radians=round(float(angular),4), joint_norm=round(float(joints),4),
                        clear=self.clear, empty=self.reading["empty_gripper"])
        # The actuator commands Cartesian displacement and rotation. Joint-space
        # redundancy is measured above, but cannot be controlled by this servo.
        if linear < 0.02 and angular < 0.20:
            self._handoff("reached_cartesian")
            self.progress_pose, self.progress_at = context.pose, self.step
            return Status.SUCCESS
        return super()._tick_route(context)

    def _fallback(self, reason):
        # If even the selected motion is unsafe or stalls, do not spend the next
        # 25 steps holding still at an unverified Start route. Resume the task
        # policy from its measured pose with the confirmed repair instruction.
        if self.repair_text and reason in {"blocked","stalled","no_eligible_anchor"}:
            self.switched = True
            self._handoff(reason)
            self.phase = "final"
            return
        super()._fallback(reason)
