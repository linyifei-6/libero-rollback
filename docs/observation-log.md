# 逐帧观测日志 `observations.jsonl`

对应 [`docs/reanchor-edge-model-plan.md`](reanchor-edge-model-plan.md) 工作包 1
的"观测字段"要求：关节角、末端位姿、夹爪与上一步动作必须能进端侧状态，而不是
只能从视频里重新估计。

## 为什么需要它

之前的 `summary.json` / `trace.jsonl` 只有事件（all_done / injection / step 计数），
没有逐帧机器人状态，所以端侧感知无法做"视觉 vs 真值"的逐帧对照。LIBERO 的
observation 本来就有这些字段（`robot0_joint_pos/qvel`、`robot0_eef_pos/quat/mat`、
`robot0_gripper_qpos/qvel`），此前只是没有落盘。

## 打开方式

```bash
# 主 CLI
libero-rollback run ... --dump-observations            # 状态 + 两路原始帧（默认）
libero-rollback run ... --dump-observations --no-dump-images  # 只存状态

# 评测脚本
python scripts/run_b_matrix.py ... --dump-observations
```

默认关闭，**不改变任何现有产物**：新文件与 `video.mp4` 同目录，旧字段和旧 schema 不动。

## 产物

```text
<output>/<suite>/<case_id>/seed-<seed>/
├── summary.json          # 原有，新增 observations 摘要（path/schema_version/rows/injections/images）
├── trace.jsonl           # 原有，未改动
├── video.mp4             # 原有，可选（--no-video 时不生成）
├── observations.jsonl    # 新增：逐帧状态历史
└── observations-frames/  # 新增：两路原始相机帧（--no-dump-images 时不生成）
    ├── 000000-agentview.jpg
    ├── 000000-wrist.jpg
    └── ...
```

## 格式（`schema_version = 1`）

首行是 header：

```json
{"schema_version":1,"event":"header","case_id":"b-l10-t000-both-l0","seed":0,
 "level":"l0","param":null,"video_fps":20,"camera":256,
 "fields":["robot0_joint_pos","robot0_joint_vel","robot0_eef_pos",
           "robot0_eef_quat","robot0_eef_mat","robot0_gripper_qpos",
           "robot0_gripper_qvel"],
 "created_at":"2026-12-09T21:00:00+0800"}
```

之后每个仿真步一行：

```json
{"schema_version":1,"event":"step","phase":"rollout","step":42,"video_frame":62,
 "action":[0.1,0.0,0.0,0.0,0.0,0.0,-1.0],
 "robot0_joint_pos":[...],"robot0_joint_vel":[...],
 "robot0_eef_pos":[...],"robot0_eef_quat":[...],"robot0_eef_mat":[[...]],
 "robot0_gripper_qpos":[...],"robot0_gripper_qvel":[...],
 "goal_truth":[true],"revoked_truth":[false],"all_done":true,"injected":false}
```

注入决策单独一行：

```json
{"schema_version":1,"event":"injection","step":180,"video_frame":200,
 "injection":{"kind":"pose","relation_after":"false", ...}}
```

### `phase`

| phase | 含义 |
|---|---|
| `init` | 初始化/回放后的起始观测（`step=0`，无视频帧） |
| `init_settle` | 初始化 settle 的每个 dummy step（`settle_index` 区分） |
| `rollout` | 注入前的策略执行步 |
| `injection` | 注入后重新生成的观测快照 |
| `settle_after_injection` | 注入后物理 settle 的每个 dummy step |
| `repair` | 注入后的策略执行步 |

### 字段

| 字段 | 形状 | 含义 |
|---|---|---|
| `step` | int | 控制步（`init_settle` 固定 0，用 `settle_index` 区分） |
| `video_frame` | int/null | 该步对应的 0 基视频帧号；无视频为 `null` |
| `action` | 7 | 本步下发动作（6 维末端增量 + 1 维夹爪）；settle 为全 0 |
| `robot0_joint_pos` | 7 | 机械臂关节角（rad） |
| `robot0_joint_vel` | 7 | 关节角速度（rad/s） |
| `robot0_eef_pos` | 3 | 末端位置，世界坐标（m） |
| `robot0_eef_quat` | 4 | 末端姿态四元数（x, y, z, w） |
| `robot0_eef_mat` | 3×3 | 末端旋转矩阵（`ee_ori_mat`，**不是** 4×4 齐次矩阵） |
| `robot0_gripper_qpos` | 2 | 两指开合（m） |
| `robot0_gripper_qvel` | 2 | 两指速度（m/s） |
| `goal_truth` / `revoked_truth` | list[bool] | 原生目标原子 / 被撤销关系的真值 |
| `all_done` / `injected` | bool | 目标是否全真 / 是否已注入 |

图像本身不编码进 JSONL（避免文本膨胀），而是写成文件并在行内记录相对路径；
见下节。

### 相机原始帧

`--video` 默认开启，但它是**带状态面板和 1 秒事件卡的合成视频**（720×900、H.264、
20 fps），不是原始传感器输入；而且可以 `--no-video` 关掉。所以
`--dump-observations` **默认同时保存两路原始相机帧**（`--no-dump-images` 可关闭），
与视频是否开启无关：

```text
observations-frames/000000-agentview.jpg    # agentview（固定相机）
observations-frames/000000-wrist.jpg        # robot0_eye_in_hand（腕部）
```

每行通过 `images` 记录相对路径：

```json
"images": {"agentview": "observations-frames/000002-agentview.jpg",
           "wrist":     "observations-frames/000002-wrist.jpg"}
```

- 分辨率：`--camera` 设定（默认 256×256），原始尺寸，不再放大到视频的 512。
- 朝向：LIBERO 渲染是上下颠倒的；落盘时已翻正，与视频一致。
- 格式：JPEG q95（低分辨率下约 19 KB/帧 ≈ 38 KB/步；600 步约 23 MB/集）。
- 缺帧时（例如初始化阶段的 obs 没有图像）该行不带 `images`。

需要无损或更大分辨率时，可后续把 `image_format` 改为 `png` 并调大 `--camera`。

## 与视频帧对齐

`video_frame` 是该步写入视频的**0 基帧号**（无视频时为 `null`）。不要假设
`video_frame == step`：注入/成功事件卡会额外插入 1 秒（默认 20 帧）画面，导致
帧号整体后移。端侧感知按 `video_frame` 回查状态即可精确对齐。

## 读取示例

```python
import json
rows = [json.loads(line) for line in open("observations.jsonl")]
header, steps = rows[0], [r for r in rows if r["event"] == "step"]
# 帧号 -> 状态
by_frame = {r["video_frame"]: r for r in steps if r["video_frame"] is not None}
state_at_62 = by_frame[62]
```

## 验证

L0 用例的端到端验证脚本：

```bash
PYTHONPATH=<repo>/experiments python experiments/edge_perception/validate_l0.py \
  --run runs/<l0-run> --out runs/<l0-run>/validation --device 0
```

它检查契约字段、两路图像与分辨率、注入事件、`revoked_truth` 与 summary 一致，并直接对
原始 agentview 帧跑 YOLO 输出逐 step 检测覆盖。结果见
[`reports/L0-OBSERVATION-VALIDATION-20261209.md`](../reports/L0-OBSERVATION-VALIDATION-20261209.md)。

## 仿真真值（评测专用）

`--dump-ground-truth` 会在 episode 目录额外写出 `ground_truth.jsonl`，包含每步物体
body 世界坐标与相机内外参。它**只用于离线打分，绝不进入模型输入**，与
`observations.jsonl` 分开存放。

`experiments/edge_perception/evaluate_gt.py` 用它把物体中心投到 agentview 像素，检查
本地检测框是否覆盖任务物体。结果见
[`reports/L0-GT-PERCEPTION-20261209.md`](../reports/L0-GT-PERCEPTION-20261209.md)。

## 历史与兼容

- 旧 run 不含 `observations.jsonl`；重跑请输出到**新目录**，不要覆盖已有结果。
- 新字段/新文件向后兼容：未开启时行为与改动前一致（默认 `False`，已有测试覆盖）。
- 若未来改字段，提升 `schema_version`，不要原地改 `1`。
