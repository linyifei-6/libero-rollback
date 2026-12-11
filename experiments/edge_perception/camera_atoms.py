"""Small goal-atom classifier with optional wrist-view evidence."""
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn


class CameraNet(nn.Module):
    def __init__(self, input_channels=3):
        super().__init__()
        layers = []
        channels = input_channels
        for width in (16, 24, 32, 48):
            layers.extend([nn.Conv2d(channels, width, 3, 2, 1, bias=False),
                           nn.BatchNorm2d(width), nn.ReLU(inplace=True)])
            channels = width
        self.features = nn.Sequential(*layers)
        self.classifier = nn.Sequential(nn.Flatten(), nn.Dropout(0.2),
                                        nn.Linear(48 * 4 * 4, 1))

    def forward(self, x):
        features = torch.nn.functional.adaptive_avg_pool2d(self.features(x), (4, 4))
        return self.classifier(features).flatten()


def patch(image, region, size=64):
    h, w = image.shape[:2]
    x1, y1, x2, y2 = np.rint(np.array(region) * [w, h, w, h]).astype(int)
    part = image[max(0,y1):min(h,y2), max(0,x1):min(w,x2)]
    return cv2.resize(part, (size, size), interpolation=cv2.INTER_AREA)


class CameraAtomClassifier:
    def __init__(self, path: str | Path):
        self.models = {}
        for item in torch.load(path, map_location="cpu", weights_only=True)["atoms"]:
            views = tuple(item.get("views", ("agentview",)))
            net = CameraNet(input_channels=3 * len(views))
            net.load_state_dict(item["weights"])
            self.models[tuple(item["atom"])] = (net.eval(), item["region"], item["threshold"],
                                                 item.get("size", 64), views)

    @torch.inference_mode()
    def predict(self, frame_bgr, atom, wrist_bgr=None):
        entry = self.models.get(tuple(atom))
        if entry is None or frame_bgr is None or frame_bgr.size == 0:
            return None
        net, region, threshold, size, views = entry
        if "wrist" in views and (wrist_bgr is None or wrist_bgr.size == 0):
            return None
        parts = [patch(frame_bgr, region, size)]
        if "wrist" in views:
            parts.append(patch(wrist_bgr, (0, 0, 1, 1), size))
        image = torch.from_numpy(np.concatenate(parts, axis=2)).permute(2, 0, 1).unsqueeze(0)
        probability = float(net(image.float().div(255)).sigmoid().item())
        return {"atom": list(atom), "truth": probability >= threshold,
                "supported": True, "confidence": probability, "reason": "camera_atom_cnn"}
