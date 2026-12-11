"""Per-control-step visual contact evidence for the stove and moka pot task."""
import cv2
import numpy as np
import torch
from torch import nn

from .precontact import rank_precontact


class TouchNetwork(nn.Module):
    def __init__(self):
        super().__init__()
        self.cnn = nn.Sequential(nn.Conv2d(6, 16, 5, 2), nn.ReLU(), nn.MaxPool2d(2),
                                 nn.Conv2d(16, 24, 3, 2), nn.ReLU(),
                                 nn.AdaptiveAvgPool2d((3, 3)), nn.Flatten())
        self.head = nn.Sequential(nn.Linear(228, 64), nn.ReLU(), nn.Linear(64, 2))

    def forward(self, image, state):
        features = self.cnn(image.float() / 255.)
        return self.head(torch.cat((features, state), 1))


class TouchMonitor:
    parts = {'turnon flat_stove_1': (0, 7),
             'on moka_pot_1 flat_stove_1_cook_region': (1, 0)}

    def __init__(self, checkpoint):
        data = torch.load(checkpoint, map_location='cpu', weights_only=True)
        if data['targets'] != ['flat_stove_1_button', 'moka_pot_1_main']:
            raise ValueError('Unexpected contact target order')
        self.model = TouchNetwork().eval()
        self.model.load_state_dict(data['weights'])
        self.mean, self.std = data['mean'], data['std']
        self.reset()

    def reset(self):
        self.scores = []
        self.poses = []

    @torch.inference_mode()
    def observe(self, obs, pose, step):
        if step != len(self.poses):
            raise ValueError('Contact monitor requires consecutive control steps')
        views = [cv2.resize(obs[key][::-1, :, ::-1], (64, 64), interpolation=cv2.INTER_AREA)
                 for key in ('agentview_image', 'robot0_eye_in_hand_image')]
        image = torch.from_numpy(np.concatenate(views, axis=2)).permute(2, 0, 1)
        state = (torch.tensor(pose.xyz + pose.fingers + pose.q) - self.mean) / self.std
        self.scores.append(self.model(image[None], state[None]).sigmoid()[0].tolist())
        self.poses.append(pose)

    def candidates(self, relation, last_true):
        if relation not in self.parts or last_true is None:
            return None, []
        target, margin = self.parts[relation]
        poses = self.poses[:last_true + 1]
        return rank_precontact([p[target] for p in self.scores[:len(poses)]],
                               [abs(p.fingers[0]-p.fingers[1]) for p in poses],
                               [p.q for p in poses], margin)
