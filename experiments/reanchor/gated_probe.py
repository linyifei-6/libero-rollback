"""Collect sensor-only visual comparisons after the first achieved subgoal.

The evaluator retains time, injection and predicate labels separately. For the
mechanism test it samples matched positive and negative image pairs, without
including case IDs, timestamps, GT objects or arm names in a model request.
"""
import json
from collections import deque
from pathlib import Path

from .memory import Frame, Pose


class ProbeRecorder:
    def __init__(self, directory: Path):
        self.directory = directory
        self.armed_at = None
        self.recent = deque(maxlen=8)
        self.pre = None
        self.finished = False
        self.directory.mkdir(parents=True, exist_ok=True)

    def __call__(self, step, obs, truth, injected_now):
        if self.finished:
            return
        if self.armed_at is None:
            if injected_now or not any(truth):
                return
            self.armed_at = step
        frame = Frame.capture(step, obs, Pose.read(obs), None)
        truth = tuple(bool(value) for value in truth)
        if not injected_now:
            self.pre = (frame, truth)
            if not self.recent or step - self.recent[-1][0].step >= 4:
                self.recent.append(self.pre)
            return
        if self.pre is None or self.pre[0].step != step:
            raise ValueError("missing same-step pre-injection observation")
        pre, prior = self.pre
        candidates = [(f, t) for f, t in self.recent if f.step < pre.step]
        events = []
        def save(name, ref, query, before, after):
            (self.directory / (name + '-reference.jpg')).write_bytes(ref.jpeg)
            (self.directory / (name + '-query.jpg')).write_bytes(query.jpeg)
            events.append(dict(pair=name, ref_step=ref.step, query_step=query.step,
                               lost_indices=[i for i,(a,b) in enumerate(zip(before,after,strict=True)) if a and not b],
                               reference_predicates=before, query_predicates=after))
        # Prefer a non-identical reference after arming. Keep the
        # physical transition even if the arm happened to remain stationary.
        if candidates:
            ref, earlier = min(candidates, key=lambda pair: abs(pre.step-pair[0].step-10))
            save('natural', ref, pre, earlier, prior)
        save('intervention', pre, frame, prior, truth)
        (self.directory/'labels.json').write_text(json.dumps(dict(armed_at=self.armed_at,events=events)))
        self.finished = True
        self.recent.clear()
