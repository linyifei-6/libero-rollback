import numpy as np
import pytest

torch = pytest.importorskip("torch")

from edge_perception.camera_atoms import CameraAtomClassifier, CameraNet, patch


def test_legacy_camera_net_output_is_unchanged_at_64_pixels():
    net = CameraNet().eval()
    image = torch.rand(2, 3, 64, 64)
    with torch.inference_mode():
        assert torch.equal(net(image), net.classifier(net.features(image)).flatten())


def test_camera_net_accepts_larger_pair_crop():
    net = CameraNet().eval()
    image = np.zeros((256, 256, 3), dtype=np.uint8)
    cropped = patch(image, [0.1, 0.2, 0.9, 0.8], 128)
    assert cropped.shape == (128, 128, 3)
    with torch.inference_mode():
        assert net(torch.from_numpy(cropped).permute(2, 0, 1)[None].float()).shape == (1,)


def test_dual_view_head_requires_wrist_image(tmp_path):
    atom = ["in", "black_book_1", "desk_caddy_1_back_contain_region"]
    model = CameraNet(input_channels=6)
    checkpoint = tmp_path / "atoms.pt"
    torch.save({"atoms": [dict(atom=atom, weights=model.state_dict(),
                                region=[0, 0, 1, 1], size=128,
                                views=["agentview", "wrist"], threshold=.5)]}, checkpoint)
    classifier = CameraAtomClassifier(checkpoint)
    image = np.zeros((256, 256, 3), dtype=np.uint8)
    assert classifier.predict(image, atom) is None
    assert classifier.predict(image, atom, image)["supported"]
