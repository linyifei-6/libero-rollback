"""Event-triggered visual loss detection with one protocol eligibility signal."""
from collections import deque
from dataclasses import dataclass
import re
from statistics import median

import numpy as np

from .call_log import CallLogError
from .controller import ReAnchorPolicy
from .memory import SENSOR_FIELDS, Frame, Pose, Relation
from .model import ModelUnavailable


class EligibilityGate:
    """Evaluator adapter. Forward a single eligibility pulse with its RGB reference."""
    def __init__(self, policy):
        self.policy = policy
        self.open = False

    def __call__(self, step, obs, truth, injected_now):
        if not self.open and not injected_now and any(truth):
            self.open = True
            self.policy.arm(step, obs)


@dataclass(frozen=True)
class DetectionSettings:
    changed_fraction: float = 0.003
    relative_change: float = 2.5
    confidence: float = 0.75
    confirm_delay: int = 3
    max_candidates: int = 8
    periodic_interval: int = 100
    recovery_checks: int = 2


class GatedPolicy(ReAnchorPolicy):
    """Cache observations locally; use paid inference on change, confirmation and routing."""
    def __init__(self, *args, detection=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.detection = detection or DetectionSettings()

    def reset_episode(self, seed):
        super().reset_episode(seed)
        self.armed = False
        self.previous = None
        self.last_intact_frame = None
        self.change_history = deque(maxlen=24)
        self.pending = None
        self.calls_started = self.route_checks = 0
        self.confirmed = False
        self.confirmed_losses = []
        self.previous_query = -10_000
        self.previous_action_closed = False
        self.grasp_frames = deque(maxlen=5)

    @staticmethod
    def _view(obs):
        return np.asarray(obs['agentview_image'])[::2, ::2].astype(np.int16)

    def arm(self, step, obs):
        if self.armed:
            return
        self.armed = True
        self.previous = Frame.capture(step, obs, Pose.read(obs), self.last_action)
        self.last_intact_frame = self.previous
        self.previous_view = self._view(obs)
        self._event('gate_open')

    def _decision(self, reference, current, hypothesis=None):
        try:
            return self.backend.detect(dict(instruction=self.instruction,current=1),
                                       {0:reference.jpeg,1:current.jpeg})
        except CallLogError:
            raise
        except ModelUnavailable as exc:
            self._event('detector_unavailable', error=str(exc))
            return None

    @staticmethod
    def _same_entity(first, second):
        left = set(re.findall(r"[a-z0-9]+", first.casefold()))
        right = set(re.findall(r"[a-z0-9]+", second.casefold()))
        return bool(left & right)

    def _change(self, now):
        change = float(np.mean(np.max(np.abs(now - self.previous_view), axis=2) > 28))
        cutoff = max(self.detection.changed_fraction,
                     self.detection.relative_change * median(self.change_history or [0]))
        self.change_history.append(change)
        return change, change >= cutoff

    def _detect(self, obs, frame):
        now = self._view(obs)
        change, candidate = self._change(now)
        previous = self.previous
        self.previous_view, self.previous = now, frame
        if self.pending:
            reference, first, first_step = self.pending
            if self.step < first_step + self.detection.confirm_delay:
                return
            self.pending = None
            verdict = self._decision(reference, frame, first)
            if verdict:
                self._event('visual_check', mode='confirm', **verdict)
            if (verdict and verdict['decision']=='lost'
                    and verdict['confidence'] >= self.detection.confidence
                    and self._same_entity(first['entity'], verdict['entity'])):
                self._activate(reference, frame, first, verdict, first_step, obs)
            return
        if (self.calls_started >= self.detection.max_candidates or
                self.step - self.previous_query < 12 or not candidate):
            periodic = (
                self.step - self.previous_query >= self.detection.periodic_interval
                and self.calls_started < self.detection.max_candidates
            )
            if not periodic:
                return
            mode = 'periodic'
        else:
            mode = 'candidate'
        self.calls_started += 1
        self.previous_query = self.step
        reference = self.last_intact_frame or previous
        result = self._decision(reference, frame)
        if result:
            self._event('visual_check',mode=mode, change=change, **result)
            if result['decision']=='lost' and result['confidence']>=self.detection.confidence:
                self.pending=(reference, result, self.step)
            elif result['decision']=='intact':
                self.last_intact_frame = frame

    def _activate(self, reference, frame, first, verdict, first_step, obs):
        self.confirmed = True
        self.loss = first['relation']
        self.origin = first_step
        self.memory.frames.update({reference.step:reference, self.step:frame})
        self.memory.relations[self.loss] = Relation(
            (first['entity'],), first_true=reference.step, last_true=reference.step,
            misses=2, state='false')
        self._event('suspected_rollback', relation=self.loss, entity=first['entity'])
        self.phase = 'confirm'
        # Local gripper transitions provide candidate history. The VLM ranks
        # those poses but never emits a movement or repair command.
        self.memory.interactions[first['entity']] = [
            step for step in self.grasp_frames if step < reference.step
        ]
        self._select(Pose.read(obs))

    def _selection_candidates(self, relation):
        return self.memory.candidates(relation)

    def _select(self, pose):
        relation = self.memory.relations[self.loss]
        candidates = self._selection_candidates(relation)
        if len(candidates) == 1:
            self._event("selection_fallback", reason="only_start_available", candidate="Start")
            self._route(candidates["Start"], None)
            return
        allowance = self._budget(pose)
        ids = [self.step, relation.last_true, *(frame.step for frame in candidates.values())]
        context = dict(
            lost=self.loss,
            entity=relation.entities[0],
            lost_relations=getattr(self, "confirmed_losses", [self.loss]),
            candidates={name: frame.step for name, frame in candidates.items()},
            budget=allowance,
        )
        proposal = self._infer("select_anchor", ids, context, candidates)
        if proposal is None or proposal["confidence"] < self.settings.threshold:
            self._event("selection_fallback", reason="no_confident_proposal", candidate="Start")
            self._route(candidates["Start"], None)
            return
        ranked = [name for name in proposal["ranking"] if name in candidates]
        if not ranked:
            self._event("selection_fallback", reason="empty_ranking", candidate="Start")
            self._route(candidates["Start"], None)
            return
        selected = ranked[0]
        self._event(
            "selected",
            candidate=selected,
            ranking=proposal["ranking"],
            candidate_frames=context["candidates"],
            budget=allowance,
        )
        self._route(candidates[selected], None)

    def predict_chunk(self, obs, instruction):
        self.instruction = instruction
        obs = {key: obs[key] for key in SENSOR_FIELDS if key in obs}
        pose=Pose.read(obs)
        frame=Frame.capture(self.step,obs,pose,self.last_action)
        if self.step==0 or self.step%5==0:
            self.memory.frames[self.step]=frame
        if self.armed and not self.confirmed:
            self._detect(obs,frame)
        action=np.asarray(self._action(obs,pose),dtype=float)
        if action.shape!=(7,) or not np.isfinite(action).all():
            raise ValueError('invalid recovery action')
        closed=action[-1]>0
        if closed and not self.previous_action_closed:
            prev=max(0, ((self.step-5)//5)*5)
            if prev in self.memory.frames and prev not in self.grasp_frames:
                self.grasp_frames.append(prev)
        self.previous_action_closed=closed
        self.last_action=action.tolist()
        self.step+=1
        return action[None,:]
