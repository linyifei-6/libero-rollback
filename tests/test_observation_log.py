"""Unit tests for the per-step observation log (no simulator required)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from libero_rollback.runner import RunConfig
from libero_rollback.runtime.observations import (
    OBSERVATION_FIELDS,
    OBSERVATION_SCHEMA_VERSION,
    ObservationLog,
)


class _ArrayLike:
    """Minimal numpy stand-in: the log only needs ``.tolist()``."""

    def __init__(self, values):
        self._values = values

    def tolist(self):
        return self._values


def _obs() -> dict:
    return {
        # Images are intentionally not copied into the state log (video covers them).
        "agentview_image": "not-part-of-the-log",
        "robot0_joint_pos": _ArrayLike([0.1, 0.2]),
        "robot0_joint_vel": [0.0, 0.0],
        "robot0_eef_pos": (0.3, 0.4, 0.5),
        "robot0_eef_quat": [0.0, 0.0, 0.0, 1.0],
        "robot0_eef_mat": _ArrayLike([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]),
        "robot0_gripper_qpos": [0.02, -0.02],
    }


def test_log_writes_header_rows_and_injection(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    with ObservationLog(
        path,
        case_id="b-l10-t000-both-l0",
        seed=0,
        level="l0",
        param=None,
        video_fps=20,
        camera=256,
    ) as log:
        log.log(phase="init", step=0, obs=_obs(), video_frame=None)
        log.log(
            phase="rollout",
            step=1,
            obs=_obs(),
            action=[0.0] * 7,
            video_frame=0,
            goal_truth=[True],
            revoked_truth=[False],
            all_done=True,
            injected=False,
        )
        log.injection(
            step=2,
            injection={"kind": "pose", "relation_after": "false"},
            video_frame=3,
        )
        assert log.rows == 2
        assert log.injections == 1

    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["event"] == "header"
    assert lines[0]["schema_version"] == OBSERVATION_SCHEMA_VERSION
    assert lines[0]["fields"] == list(OBSERVATION_FIELDS)
    assert lines[0]["case_id"] == "b-l10-t000-both-l0"

    assert lines[1]["event"] == "step"
    assert lines[1]["phase"] == "init"
    assert lines[2]["phase"] == "rollout"
    # numpy-like values are flattened to JSON primitives
    assert lines[2]["robot0_joint_pos"] == [0.1, 0.2]
    assert lines[2]["robot0_eef_mat"][0] == [1, 0, 0, 0]
    assert lines[2]["video_frame"] == 0
    assert lines[2]["action"] == [0.0] * 7
    assert lines[2]["goal_truth"] == [True]
    assert lines[2]["all_done"] is True
    assert "agentview_image" not in lines[2]
    assert "images" not in lines[2]  # images_dir not requested

    assert lines[3]["event"] == "injection"
    assert lines[3]["video_frame"] == 3
    assert lines[3]["injection"]["kind"] == "pose"


def test_log_is_flushed_before_close(tmp_path: Path) -> None:
    """History must survive a crash: each row is on disk immediately."""

    path = tmp_path / "obs.jsonl"
    log = ObservationLog(path, case_id="case", seed=1)
    log.log(phase="rollout", step=1, obs=_obs())
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2  # header + row
    log.close()
    with pytest.raises(RuntimeError):
        log.log(phase="rollout", step=2, obs=_obs())


def test_dump_observations_is_opt_in() -> None:
    config = RunConfig()
    assert config.dump_observations is False
    assert config.as_dict()["dump_observations"] is False
    assert RunConfig(dump_observations=True).as_dict()["dump_observations"] is True
    assert "agentview_image" not in OBSERVATION_FIELDS


def test_run_case_writes_observations(tmp_path: Path, monkeypatch) -> None:
    """End-to-end wiring through run_case with the fake simulator."""

    pytest.importorskip("numpy")
    import test_runner_static as fake_sim

    fake_sim._install_fake_simulation(monkeypatch)
    monkeypatch.setattr(
        fake_sim._FakeInjector,
        "set_pending_indices",
        lambda self, indices: None,
        raising=False,
    )
    summary, summary_path = fake_sim._run_fake_case(
        tmp_path, "b-goal-t000-g-l0", dump_observations=True
    )
    assert summary["status"] == "ok", summary.get("error")

    path = summary_path.parent / "observations.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["event"] == "header"
    steps = [row for row in rows if row["event"] == "step"]
    phases = {row["phase"] for row in steps}
    assert {"init", "init_settle", "rollout", "injection", "repair"} <= phases
    assert any(row["event"] == "injection" for row in rows)

    # The fake observation carries eef/gripper; unset sensors stay absent.
    assert steps[1]["robot0_eef_pos"] == [0.0, 0.0, 0.0]
    assert "robot0_joint_pos" not in steps[1]
    assert summary["observations"]["rows"] == len(steps)
    assert summary["observations"]["schema_version"] == OBSERVATION_SCHEMA_VERSION
    assert summary["observations"]["injections"] == 1
    assert summary["observations"]["images"] == 0  # fake obs has no camera frames


def test_ground_truth_log_is_separate_and_versioned(tmp_path: Path) -> None:
    from libero_rollback.runtime.ground_truth import GroundTruthLog

    path = tmp_path / "ground_truth.jsonl"
    with GroundTruthLog(
        path,
        case_id="case",
        seed=0,
        cameras={
            "agentview": {
                "pos": [0.0, 0.0, 1.0],
                "mat": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                "fovy": 45.0,
                "width": 256,
                "height": 256,
            }
        },
        body_names=["bowl", "stove"],
        image_width=256,
        image_height=256,
    ) as log:
        log.log(step=0, phase="init", objects={"bowl": [0.1, 0.2, 0.3]}, goal_truth=[True])
        assert log.rows == 1

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["event"] == "header"
    assert rows[0]["body_names"] == ["bowl", "stove"]
    assert rows[0]["cameras"]["agentview"]["fovy"] == 45.0
    assert rows[1]["objects"]["bowl"] == [0.1, 0.2, 0.3]
    assert rows[1]["goal_truth"] == [True]


def test_log_saves_raw_camera_frames(tmp_path: Path) -> None:
    """Two camera views are written even when the annotated video is off."""

    np = pytest.importorskip("numpy")
    pytest.importorskip("PIL")

    path = tmp_path / "observations.jsonl"
    frames = tmp_path / "observations-frames"
    agent = np.zeros((4, 6, 3), dtype=np.uint8)
    agent[0, :, :] = 255  # white top row; stored flipped to match video orientation
    wrist = np.full((4, 6, 3), 7, dtype=np.uint8)

    obs = _obs()
    obs["agentview_image"] = agent
    obs["robot0_eye_in_hand_image"] = wrist
    with ObservationLog(path, case_id="case", seed=0, images_dir=frames) as log:
        log.log(phase="rollout", step=1, obs=obs, action=[0.0] * 7)
        assert log.images == 2

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    images = rows[1]["images"]
    assert images["agentview"].endswith("000000-agentview.jpg")
    assert images["wrist"].endswith("000000-wrist.jpg")
    assert (frames / "000000-agentview.jpg").is_file()
    assert (frames / "000000-wrist.jpg").is_file()

    from PIL import Image

    arr = np.asarray(Image.open(frames / "000000-agentview.jpg"))
    assert arr.shape == (4, 6, 3)
    assert arr[-1].mean() > 200  # flipped: original top row is now the bottom
    assert arr[0].mean() < 50
