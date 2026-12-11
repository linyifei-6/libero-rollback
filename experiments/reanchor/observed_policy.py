"""Sensor-driven relation monitoring and the existing clearance/handoff controller."""
from time import monotonic

from .clearance_policy import ClearancePolicy
from .memory import SENSOR_FIELDS, Frame, Pose


class ObservedPolicy(ClearancePolicy):
    """Sample explicit predicate states; arm and confirm from observations alone."""

    def reset_episode(self, seed):
        super().reset_episode(seed)
        self.goal_true_streak = 0
        self.goal_monitor_armed = False
        self.gripper_closed_last_step = False
        self.gripper_closures = []
        self.pose_history = []
        if getattr(self, "touch_monitor", None) is not None:
            self.touch_monitor.reset()

    def _selection_candidates(self, relation):
        candidates = {}
        for name in self.confirmed_losses:
            candidates.update(self.memory.candidates(self.memory.relations[name]))
        # Gripper transitions identify possible pre-contact frames, without assigning
        # them to an object. The selector receives their images to assess relevance.
        for step in self.grasp_frames:
            if 0 < step < relation.last_true and step in self.memory.frames:
                candidates.setdefault(f"frame-{step}", self.memory.frames[step])
        return candidates

    def _select(self, pose):
        oracle_steps = getattr(self, "oracle_anchor_steps", None)
        if oracle_steps is not None and self.loss in oracle_steps:
            step = oracle_steps[self.loss]
            if 0 < step < len(self.pose_history) and self._budget(pose)["local"] > 0:
                self._event("selected", candidate=f"frame-{step}", source="oracle_contact")
                self._route(Frame(step, self.pose_history[step], b"", None), None)
                return
        touch = getattr(self, "touch_monitor", None)
        if getattr(self, "use_touch_anchor", False) and touch is not None:
            relation = self.memory.relations[self.loss]
            onset, ranked = touch.candidates(self.loss, relation.last_true)
            allowance = self._budget(pose)
            if ranked and allowance["local"] > 0:
                step = ranked[0]
                self._event("selected", candidate=f"frame-{step}", ranking=ranked,
                            onset=onset, budget=allowance, source="precontact",
                            target_xyz=touch.poses[step].xyz,
                            target_fingers=touch.poses[step].fingers)
                self._route(Frame(step, touch.poses[step], b"", None), None)
                return
            self._event("selection_fallback", reason="no_eligible_precontact_anchor",
                        candidate="Start", onset=onset)
        if getattr(self, "use_gripper_anchor", False) and self.loss.startswith(("on ", "in ")):
            relation = self.memory.relations[self.loss]
            first_true = relation.first_true
            closures = [step for step in self.gripper_closures
                        if first_true is not None and 0 < step < first_true
                        and first_true - step <= 120]
            if closures and self._budget(pose)["local"] > 0:
                step = max(1, closures[-1] - 5)
                frame = Frame(step, self.pose_history[step], b"", None)
                self._event("selected", candidate=f"frame-{step}",
                            source="gripper_precontact", closure=closures[-1],
                            first_true=first_true)
                self._route(frame, None)
                return
        super()._select(pose)

    def configure_goal_order(self, goal_atoms):
        """Bind visual relation IDs to the evaluator's static task declaration order."""
        configure_atoms = getattr(self.backend, "configure_goal_atoms", None)
        if configure_atoms is not None:
            self.goal_relation_order = configure_atoms(goal_atoms)
            return
        aliases = {
            "turnon": ("powered_on", "turned_on", "stove_on"),
            "on": ("on", "placed_on", "moka_pot_on_stove"),
            "in": ("in", "inside"),
        }
        ordered = []
        for atom in goal_atoms:
            predicate = str(atom[0]).lower()
            ordered.extend(key for key in aliases.get(predicate, (predicate,)) if key not in ordered)
        self.goal_relation_order = ordered

    def predict_chunk(self, obs, instruction):
        self.instruction = instruction
        sensors = {k: obs[k] for k in SENSOR_FIELDS if k in obs}
        current_pose = Pose.read(sensors)
        self.pose_history.append(current_pose)
        closed_now = bool(self.last_action and self.last_action[-1] > 0)
        if closed_now and not self.gripper_closed_last_step:
            self.gripper_closures.append(self.step)
        self.gripper_closed_last_step = closed_now
        touch = getattr(self, "touch_monitor", None)
        if touch is not None and not self.confirmed:
            touch.observe(sensors, current_pose, self.step)
        if not self.confirmed and self.step % self.settings.cadence == 0:
            pose = current_pose
            frame = Frame.capture(self.step, sensors, pose, self.last_action)
            self.memory.frames[self.step] = frame
            closed = bool(self.last_action and self.last_action[-1] > 0)
            if closed and not self.previous_action_closed:
                self.grasp_frames.append(max(0, self.step - self.settings.cadence))
            self.previous_action_closed = closed
            ids = sorted({0, self.step, max(0, self.step - self.settings.cadence)})
            observe_images = getattr(self.backend, "observe_images", None)
            observe_image = getattr(self.backend, "observe_image", None)
            if observe_images is None and observe_image is None:
                result = self._infer("observe", ids, {})
            else:
                started = monotonic()
                if observe_images is not None:
                    result = observe_images(sensors["agentview_image"],
                                            sensors.get("robot0_eye_in_hand_image"),
                                            step=self.step)
                else:
                    result = observe_image(sensors["agentview_image"], step=self.step)
                self._event(
                    "inference",
                    method="observe",
                    backend="camera_atom_cnn",
                    seconds=monotonic() - started,
                )
            self.memory.update(result, self.step, record_interactions=True,
                               min_confidence=0.0 if observe_image is not None else None)
            self._event("observation", relations=result["relations"], interactions=result["interactions"])
            order = getattr(self, "goal_relation_order", list(self.memory.relations))
            states = {item["id"]: item["state"] for item in result["relations"]}
            if not self.goal_monitor_armed:
                self.goal_true_streak = (
                    self.goal_true_streak + 1
                    if order and all(states.get(name) == "true" for name in order)
                    else 0
                )
                if self.goal_true_streak >= self.settings.confirmations:
                    self.goal_monitor_armed = True
                    self._event("goal_monitor_armed", relations=order)
            losses = (
                [name for name in order
                 if self.memory.relations[name].misses >= self.settings.confirmations]
                if self.goal_monitor_armed else []
            )
            # Preserve task declaration order from the instruction. In the tested
            # case this is s1 (stove_on), then s2 (moka_pot_on_stove).
            if losses and not self.confirmed:
                self.confirmed_losses = [name for name in order if name in losses]
                self.confirmed_losses.extend(name for name in losses
                                             if name not in self.confirmed_losses)
                self.loss = self.confirmed_losses[0]
                relation = self.memory.relations[self.loss]
                self.confirmed = True
                self.origin = self.step - (relation.misses - 1) * self.settings.cadence
                self._event("suspected_rollback", relation=self.loss, losses=losses,
                            reference_step=relation.last_true, first_false=self.origin)
                if touch is not None:
                    onset, ranked = touch.candidates(self.loss, relation.last_true)
                    self._event("precontact_candidates", relation=self.loss, onset=onset,
                                ranking=ranked, poses=[vars(touch.poses[t]) for t in ranked])
                self._select(pose)
        # Run the shared behavior tree without its legacy evaluator-gated monitor.
        pose = current_pose
        action = self._action(sensors, pose)
        action = __import__("numpy").asarray(action, dtype=float)
        self.last_action = action.tolist()
        self.step += 1
        return action[None, :]
