# 消融实验设计：回放 / Static / Arm-pose 2×2

> 状态：**设计中 → 冒烟实现**（2026-11-26，分支 `Ablation`）
> 关联：[dataset-scale.md](dataset-scale.md)、`src/libero_rollback/runner.py`

---

## 0. 要回答的问题

主表说"VLA 在目标被撤销后恢复率只有 4%–37%"。审稿人会问三个替代解释：

| # | 替代解释 | 对应消融 |
|---|---|---|
| H1 | 注入后的**物体/关节构型**本来就不会做（静态能力不足，不是回滚失败） | **Static** |
| H2 | 失败只是因为注入瞬间的**机械臂构型/视角**（控制层伪影） | **Replay-arm** |
| H3 | 状态本身可做，但模型**不能从被破坏的状态重新开始**（缺中途重规划/检测） | **Replay-full (cold)** |

只有把 H1–H3 都排掉，"回滚恢复"才是独立能力。

---

## 1. 六个条件

所有条件共用 `(case, init_row, seed)`，以 case 为 block；base/dynamic 复用主表数据。

| 条件 | 起点 | 起始 arm | 起始 object | 注入 | 状态 |
|---|---|---|---|---|---|
| **Base** | reset | init | init | 无 | C0（已有，复用） |
| **Dynamic** | reset → all_done | init | init | 中途 | B rollback（已有，复用） |
| **Static-obj** | reset | init | 注入后 | 无 | `--static-init`（已实现） |
| **Replay-arm** | reset | 注入时 | init | 无 | 新增 `--replay-mode arm` |
| **Static-both** | reset | 注入时 | 注入后 | 无 | 待实现（static + arm 组合） |
| **Replay-full** | 注入态 | 注入时 | 注入时 | 无 | 新增 `--replay-mode cold` |

辅助条件（管线自检，不进主结论）：

| 条件 | 含义 | 验收 |
|---|---|---|
| **R-warm** | 注入态 + 恢复 action chunk/历史 buffer | 应复现 Dynamic 的 success/recovered |

> R-warm 复现不了，说明状态抓漏了，回放管线不可信；此时 Replay-full 的结论只能作为"冷启动"解释。

### 解释规则

| 观察 | 结论 |
|---|---|
| Static ≈ Base 且 Replay-arm ≈ Base，但 Dynamic ≪ Base | 失败是**过程/检测**问题 → 支撑 benchmark 核心主张 |
| Static ≪ Base | 该构型静态不可解 → **回滚结论被高估**，必须报 |
| Replay-arm ≪ Base | 失败来自机械臂构型/视角 → 控制层伪影 |
| Replay-full ≈ Base | 从注入态重新开始能做 → 缺的是**中途重规划** |
| Replay-full ≪ Base | 状态本身不可完成（够不到/碰撞/遮挡） |

### 规模

消融不必全量：**120 条分层子集**（4 套件 × 30，按 L0/L1/L2 与族分层），I=1。
后 5 个条件各 120 条 → **600 episodes/模型**，约 7.5 GPU·h。

---

## 2. 状态记录 schema

注入完成后（含 `settle_after_injection`）落盘到
`<episode_dir>/state/injection.{npz,json}`。

### npz（数值）

| key | 形状 | 说明 |
|---|---|---|
| `sim_state` | `(1+nu+nv,)` | `sim.get_state().flatten()` = `[time, qpos, qvel]`，与 `.pruned_init` 同格式 |
| `ctrl` | `(nu,)` | 注入瞬间的执行器控制量 |
| `qacc_warmstart` | `(nv,)` | MuJoCo 求解器 warmstart，影响接触丰富任务的复现 |
| `robot_joint_names` | `(nr,)` | `robot0_*` / `gripper0_*` 的关节名 |
| `robot_qpos` / `robot_qvel` | `(nr,)` | 机械臂关节值（arm-only 回放用） |
| `eef_pos` / `eef_quat` / `gripper_qpos` | — | 分析用 |

### json（元数据 + static target）

```json
{
  "case_id": "b-goal-t000-g-l1-d03",
  "suite": "goal", "init_row": 0, "seed": 0, "step": 143,
  "instruction": "open the middle drawer ...",
  "bddl": ".../open_the_middle_drawer_of_the_cabinet.bddl",
  "goal_truth": [true], "revoked_truth": [false],
  "targets": {
    "wooden_cabinet_1": {"joint": {"wooden_cabinet_1_middle_region": 0.21}}
  },
  "static_target": {
    "free": {"akita_black_bowl_1": {"position": [...], "quat": [...]}},
    "joint": {"wooden_cabinet_1": {"wooden_cabinet_1_middle_region": 0.21}}
  }
}
```

`static_target` 的结构与 `--static-targets` 的 JSON 完全一致，因此可以由 dump 直接汇总成
一份 `static-targets.json`（见 `scripts/build_static_targets_from_dumps.py`）。

存储量：约 100 KB/case，402 条 × 3 init ≈ 120 MB。

---

## 3. 回放协议

### 3.1 Replay-full（cold）

1. 正常创建 env（同一 BDDL），`env.reset()`。
2. `env.set_init_state(sim_state)`（内部 `set_state_from_flattened` + `forward`）。
3. 写回 `ctrl`、`qacc_warmstart`，再 `forward()`。
4. 策略按**新 episode** 初始化（清 action chunk、清历史 buffer），`reset_episode(seed)`。
5. 不触发注入，跑到 `all(goal)` 即停，或 600 步上限。
6. 判定：`success = all(final_goal)`；`recovered` 记 `null`（该条件没有"被撤销"语义）。

### 3.2 Replay-arm

1. 正常 `set_init_state(init_row)` + settle。
2. 把 `robot_joint_names` 对应的 qpos 写成注入时的值，qvel 置 0。
3. `forward()` + `regenerate_obs_from_state`，其余同 cold。

> 注意：arm 在目标处、物体在起点，是策略从未见过的 OOD 状态。**失败不能直接归因**，
> 只能作为"arm 单独是否足够解释"的上界。

### 3.3 Static

已实现：`--static-init --static-targets <json>`，t=0 写入注入后的物体/关节位姿，
不触发、不回滚，成功即停。

### 3.4 R-warm（自检，可选）

需要恢复：policy 的 pending chunk、观测历史 buffer、controller setpoint（OSC 的
`goal_pos/goal_ori/interpolator`）、RNG state。当前 `--dump-state` 已记录 chunk 之外的全部
数值状态；chunk 与历史 buffer 的恢复按 adapter 逐个实现。

---

## 4. 保真度与已知风险

| 风险 | 处理 |
|---|---|
| MuJoCo warmstart 丢失导致轨迹漂移 | 记录并恢复 `qacc_warmstart`；验收标准：R-warm 的 success/recovered 与 Dynamic 一致、步数差 < 5% |
| GPU/CPU 渲染不影响物理，但不同 binary 可能不同 | provenance 记录 mujoco/robosuite 版本与 sim_state sha256 |
| action-chunk 队列被清空 | 这是 cold 的**定义**，必须在论文协议里写明 |
| 部分策略有隐状态（历史 buffer / latent） | cold 条件下按"无历史"处理，并在 limitation 说明 |
| `set_init_state` 不做 `check_success` 重置 | 注入态通常已成功一次；replay 的 success 以 `all(goal)` 为准，不看 `done` |
| 单卡多进程时 pi05 的 XLA BFC 池按“当前可用显存”分配 | 第二个进程池会显著变小并在加载时 OOM；用 `XLA_PYTHON_CLIENT_ALLOCATOR=platform`（实测每进程约 7 GB），单张 80GB 卡可跑 4 个 pi05 worker |
| CUDA 默认按 `FASTEST_FIRST` 排序，`CUDA_VISIBLE_DEVICES=5` 不一定对应 `nvidia-smi` 的 index 5 | 必须同时设 `CUDA_DEVICE_ORDER=PCI_BUS_ID`，否则会静默跑到别的卡上 |

---

## 5. 分析

以 `(case, init_row)` 为 block：

- **配对比较**：Replay/Dynamic、Static/Base 用 McNemar 精确检验（只统计不一致对）；
- **Δ 定义**：
  - `Δ_obj = S(Base) − S(Static)`
  - `Δ_arm = S(Base) − S(Replay-arm)`
  - `Δ_state = S(Base) − S(Replay-full)`
  - `Δ_history = S(Replay-full) − S(Dynamic)`
- **交互**：`S(Static-both) − S(Static-obj) − S(Replay-arm) + S(Base)`；
- **聚类**：同一任务的 case 共享 base，独立单位是 task；报 task-cluster bootstrap。

### 预期结果形态

| 模型类型 | 预期 |
|---|---|
| 强静态、弱回滚（Light-WAM 95% 原生 / 5.7% B） | Static 高、Replay-full 高、Dynamic 低 → Δ_history 大 |
| 弱静态（SmolVLA 35%） | Static 低，需先排除 H1 再谈回滚 |
| 中等（pi05 24.5% B） | 三者都有差距，看 Δ 的相对大小 |

---

## 6. 冒烟验收（本次）

- [ ] `--dump-state` 对 pi05 的 B case 产出 `state/injection.npz/json`
- [ ] `--replay-state` cold 能从注入态起跑，视频里起点是"被撤销后"的状态
- [ ] `--replay-mode arm` 起点物体在 init、arm 在注入位姿
- [ ] `--static-init` 与 dump 的 `static_target` 对齐
- [ ] 同一 case 四条件（dynamic / static / arm / cold）视频可并排审核
- [ ] 至少 1 个 case 的 R-warm 复现 Dynamic 判定（可选，时间允许）

---

## 7. 实现入口

| 功能 | 开关 | 代码 |
|---|---|---|
| 注入状态落盘 | `--dump-state` | `runner._dump_injection_state` |
| 全状态回放 | `--replay-state <dir> --replay-mode cold` | `runner._apply_replay_full` |
| arm-only 回放 | `--replay-mode arm` | `runner._apply_replay_arm` |
| static 对照 | `--static-init --static-targets` | `runtime/perturbation.py::_apply_static_target` |
| targets 汇总 | — | `scripts/build_static_targets_from_dumps.py` |
| 消融报告 | — | `scripts/build_ablation_report.py` |
