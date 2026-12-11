"""Expose frozen, per-atom image classifiers to the observation-driven monitor."""

import numpy as np

from edge_perception.camera_atoms import CameraAtomClassifier

from .model import UnknownBackend, unknown


class CameraAtomBackend(UnknownBackend):
    # No anchor-ranking head. The inherited selector abstains, allowing the
    # controller's standard Start fallback when there is no attributed anchor.
    model = "camera_atom_cnn"

    def __init__(self, checkpoint):
        self.classifier = CameraAtomClassifier(checkpoint)
        self.checkpoint = str(checkpoint)
        self.goal_atoms = ()

    def configure_goal_atoms(self, atoms):
        self.goal_atoms = tuple(tuple(str(part).lower() for part in atom) for atom in atoms)
        return [" ".join(atom) for atom in self.goal_atoms]

    def observe_image(self, raw_agentview, *, step):
        return self.observe_images(raw_agentview, None, step=step)

    def observe_images(self, raw_agentview, raw_wrist, *, step):
        if not self.goal_atoms:
            raise RuntimeError("Camera observer needs the declared task goal atoms")
        # ObservationLogger writes vertically flipped RGB. Offline inference
        # reads that image as BGR. Match its pixel grid before applying the ROI.
        frame = np.ascontiguousarray(raw_agentview[::-1, :, ::-1])
        wrist = (np.ascontiguousarray(raw_wrist[::-1, :, ::-1])
                 if raw_wrist is not None else None)
        result = unknown()
        for atom in self.goal_atoms:
            prediction = self.classifier.predict(frame, atom, wrist)
            state = "unknown"
            confidence = 0.0
            probability = cutoff = None
            if prediction is not None:
                probability = prediction["confidence"]
                cutoff = self.classifier.models[atom][2]
                state = "true" if prediction["truth"] else "false"
                confidence = probability if prediction["truth"] else 1 - probability
            result["relations"].append({
                "id": " ".join(atom), "entities": list(atom[1:]),
                "state": state, "confidence": confidence, "evidence": step,
                "positive_probability": probability, "decision_threshold": cutoff,
            })
        return result
