"""Rank candidate control steps preceding the first sustained part contact."""
import numpy as np


def rank_precontact(probability, aperture, joints, margin):
    probability = np.asarray(probability, dtype=float)
    aperture = np.asarray(aperture, dtype=float)
    joints = np.asarray(joints, dtype=float)
    if len(probability) != len(aperture) or len(aperture) != len(joints):
        raise ValueError("contact evidence must share the same control-step index")
    valid_score = np.isfinite(probability) & (probability >= 0) & (probability <= 1)
    touching = valid_score & (probability >= .5)
    separated = valid_score & (probability <= .2)
    onset = next((i for i in range(len(touching) - 2) if touching[i:i+3].all()), None)
    if onset is None:
        return None, []
    candidates = []
    for i in range(max(2, onset - 40), onset - 2 - margin):
        window = slice(i - 2, i + 3)
        if not separated[window].all() or not np.isfinite(aperture[window]).all():
            continue
        path = joints[i:onset+1]
        if np.ptp(aperture[window]) > .003 or not np.isfinite(joints[i-2:onset+1]).all():
            continue
        cost = np.linalg.norm(np.diff(path, axis=0), axis=1).sum()
        candidates.append((cost, i))
    return onset, [i for _, i in sorted(candidates)[:4]]
