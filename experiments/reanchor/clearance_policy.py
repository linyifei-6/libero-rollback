"""Move to a selected historical pose in three measured Cartesian stages."""
from dataclasses import replace
from .execution import pose_error, servo
from .gated_policy import GatedPolicy
from .tree import Status


class ClearancePolicy(GatedPolicy):
    def _route(self, frame, clear):
        super()._route(frame,clear)
        self.stage = "open"
        self.stage_steps = 0
        self.stage_pose = None

    def _tick_route(self, context):
        if self.phase != "route":
            return Status.SUCCESS
        now = context.pose
        if self.stage_pose is None:
            self.stage_pose = now
            self.high = max(now.xyz[2],self.memory.frames[0].pose.xyz[2],self.target.pose.xyz[2])
        target=self.target.pose
        if self.stage == 'open':
            opening=abs(now.fingers[0]-now.fingers[1])
            opened=opening>=0.065
            if not opened and self.stage_steps<18:
                self.stage_steps+=1
                context.action=[0.0]*6+[-1.0]
                return Status.RUNNING
            if not opened:
                self._event('opening_unverified', opening=opening,
                            fingers=now.fingers, commanded_steps=self.stage_steps,
                            threshold=0.065)
                self._fallback('opening_unverified')
                if self.phase == 'route':
                    context.action=[0.0]*6+[-1.0]
                    return Status.RUNNING
                return Status.SUCCESS
            self.stage='lift'
            self.stage_steps=0
        if self.stage=='lift':
            waypoint=replace(self.stage_pose,xyz=(*self.stage_pose.xyz[:2],self.high))
        elif self.stage=='traverse':
            waypoint=replace(target,xyz=(*target.xyz[:2],self.high))
        else:
            waypoint=target
        linear,angular,joints=pose_error(now,waypoint)
        if self.stage_steps%10==0:
            self._event('waypoint',stage=self.stage,metres=round(linear,4),radians=round(float(angular),3))
        if linear<.014 and angular<.15:
            if self.stage=='descend':
                self._event('anchor_verified',target=self.target.step,metres=linear,
                            radians=float(angular),joint_norm=float(joints),
                            target_xyz=self.target.pose.xyz,actual_xyz=now.xyz,
                            target_fingers=self.target.pose.fingers,
                            actual_fingers=now.fingers)
                self._handoff('reached_cartesian')
                self.progress_pose,self.progress_at=now,self.step
                # Keep the real policy running after a metered physical handoff.
                self.phase='final'
                return Status.SUCCESS
            self.stage='traverse' if self.stage=='lift' else 'descend'
            self.stage_steps=0
            return self._tick_route(context)
        if self.stage_steps>=90:
            self._event('waypoint_timeout',stage=self.stage,metres=linear,radians=float(angular))
            self._fallback('waypoint_timeout')
            if self.phase == 'route':
                context.action=[0.0]*6+[-1.0]
                return Status.RUNNING
            return Status.SUCCESS
        self.stage_steps+=1
        context.action=servo(now,waypoint).tolist()
        return Status.RUNNING
