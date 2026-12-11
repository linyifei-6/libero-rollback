"""Project logged control steps onto the sensor-only replay contract."""

ROBOT_CHANNELS = (
    "robot0_joint_pos", "robot0_joint_vel", "robot0_eef_pos", "robot0_eef_quat",
    "robot0_gripper_qpos", "robot0_gripper_qvel",
)


def sensor_step(record):
    """Use the recorded image references; filenames and control steps can differ."""
    return {
        "step": record["step"],
        "action": record["action"],
        "images": {view: record["images"][view] for view in ("agentview", "wrist")},
        **{key: record[key] for key in ROBOT_CHANNELS},
    }
