"""Gate inference on localized image changes outside the recent moving region."""
from collections import deque

import numpy as np
from PIL import Image, ImageFilter

from .gated_policy import GatedPolicy


class PatchGatePolicy(GatedPolicy):
    """Three prior motion masks, evaluated only on images from the fixed camera."""
    def reset_episode(self, seed):
        super().reset_episode(seed)
        self.motion_masks = deque(maxlen=3)
        self.previous_view = None

    def _change(self, now):
        difference = np.max(np.abs(now - self.previous_view), axis=2)
        moving = difference > 24
        if self.motion_masks:
            mask = np.maximum.reduce(self.motion_masks)
            expected = np.asarray(Image.fromarray(mask).filter(ImageFilter.MaxFilter(9)))
            novel = moving & (expected == 0)
        else:
            novel = moving
        self.motion_masks.append(moving.astype(np.uint8))
        # Prefix sums give the mean intensity in each 8x8 region of the
        # half-resolution image without transmitting a frame to the VLM.
        weights = (difference * novel).astype(np.int32)
        if min(weights.shape) < 8:
            strength = float(weights.max()) / 255
        else:
            sums = np.pad(weights, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
            windows = sums[8:, 8:] - sums[:-8, 8:] - sums[8:, :-8] + sums[:-8, :-8]
            strength = float(windows.max()) / (64 * 255)
        return strength, strength >= 0.18 and novel.mean() >= 0.005

    def predict_chunk(self, obs, instruction):
        if not self.armed:
            now = self._view(obs)
            if self.previous_view is not None:
                self.motion_masks.append((np.max(np.abs(now - self.previous_view), axis=2) > 24).astype(np.uint8))
            self.previous_view = now
        return super().predict_chunk(obs, instruction)
