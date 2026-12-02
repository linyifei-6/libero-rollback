# 消融臂详解与"未对齐"清单

> 2026-11-27｜分支 `Ablation`｜配套实现：`src/libero_rollback/runner.py`
> 设计摘要见 [ablation-design.md](ablation-design.md)，结果见 [ablation-results-20261127.md](ablation-results-20261127.md)

## 0. 命名（采用 LIBERO-Plus 的维度语言）

| 旧名（代码/日志） | 论文用名 | LIBERO-Plus 对应维度 | 定义 |
|---|---|---|---|
| dynamic | **rollback** | —（本 benchmark 的干预） | 任务完成后撤销被撤销关系，继续跑 |
| static | **move** | Objects Layout | t=0 把目标物体/关节移到“注入后”的位姿，机械臂留在 init |
| arm | **arm** | Robot Initial States | t=0 只把机械臂放到注入时刻的关节构型，物体留在 init |
| cold | **replay (cold)** | Objects Layout + Robot Initial States | 从注入后的完整 sim state 冷启动（新策略、无历史） |
| warm | **replay (warm)** | 同上 + 策略状态 | 恢复 RNG/controller，尝试复现 rollback |
| base | **base (C0)** | No perturbation | 无注入对照 |

机器可读的目录与开关（`dyn-all/`、`static/`、`--static-init`、`replay-mode cold`）保持不变以兼容已有产物；
论文与报告里一律用上表的**论文用名**。

---

## 1. 六个臂各是什么

所有臂共享：同一 BDDL、同一 `(case, init_row, seed)`、同一策略 checkpoint。
"注入"指 B 套件在 `all_done + delay` 后对被撤销关系施加的状态改写。

| 臂 | 起点状态 | 策略状态 | 有无注入 | 代码开关 | 回答的问题 |
|---|---|---|---|---|---|
| **base** | 官方 init | 新 episode | 无 | C0 case（同任务） | 这个任务本身会做吗？ |
| **rollback** | 官方 init，跑到 `all_done` | 连续运行，injection 后**清空 action chunk** | 有 | 默认 B 运行 | 注入后能恢复吗？（主指标） |
| **move** | 官方 init | 新 episode | 无；t=0 写入注入后的**物体/关节**位姿 | `--static-init --static-targets` | 注入后的物体构型本身可解吗？（H1） |
| **arm** | 官方 init | 新 episode | 无；t=0 只写入注入时刻的**机械臂 qpos** | `--replay-state … --replay-mode arm` | 机械臂构型单独能解释失败吗？（H2） |
| **cold** | **注入后的完整 sim state** | 新 episode（清 chunk、无历史） | 无 | `--replay-state … --replay-mode cold` | 从坏状态冷启动能做完吗？ |
| **warm** | 注入后的完整 sim state | **延续**原 sampler（恢复 RNG/controller goal） | 无 | `--replay-state … --replay-mode warm` | warm 能否复现 rollback？（保真度自检） |

每个臂的视频与判定在 `experiments/runs/ablation-*/<model>/report/index.html`。

---

## 2. 每个臂改变了什么

| 臂 | 物体/关节 | 机械臂 | 速度/接触 | 策略历史 | action chunk | RNG |
|---|---|---|---|---|---|---|
| base | init | init | init | 无 | 新 | seed |
| rollback | init→注入后 | 随轨迹 | 随轨迹 | **完整** | 注入时清空 | 连续 |
| move | **注入后** | init | init | 无 | 新 | seed |
| arm | init | **注入时** | init（qvel=0） | 无 | 新 | seed |
| cold | **注入后** | **注入时** | **注入时** | 无 | 空 | seed |
| warm | **注入后** | **注入时** | **注入时** | 尝试恢复 | 空 | **注入时** |

因此：

- `static vs base` 只动物体 → H1。
- `arm vs base` 只动机械臂（物体在 init）→ H2；但这是 OOD 状态（机械臂在目标处、物体在起点），只能当上界。
- `cold vs static` 的差 = 机械臂 + 速度/接触 + 无历史。
- `cold vs rollback` 的差 = 策略是否有"自己走到这里"的历史（chunk 已被 rollback 清空，所以不是 chunk 的差异）。

---

## 3. 已对齐的部分

`--dump-state` 在每个 case 注入完成（含 settle）后写 `state/injection.npz` + `injection.json`：

| 内容 | 是否精确恢复 | 说明 |
|---|---|---|
| `sim_state`（`[time,qpos,qvel]`） | ✅ | `env.set_init_state()`，与 `.pruned_init` 同格式 |
| `sim.data.ctrl` | ✅ | `ctrl` 单独保存并写回 |
| `qacc_warmstart` | ✅ | 恢复后 `sim.forward()` |
| 机械臂关节 qpos/qvel | ✅ | arm 臂按关节名写回，qvel 置 0 |
| OSC `goal_pos` / `goal_ori` | ✅（warm 臂） | cold 臂用 `controller.reset_goal()` 重锚到当前位姿 |
| torch / CUDA RNG | ✅（warm） | `get_rng_state` / `set_rng_state` |
| numpy RNG | ✅（warm） | 完整 MT19937 状态 |
| JAX `Policy._rng` | ✅（warm，pi05） | `jax.random.key_data` / `wrap_key_data` |
| action chunk 队列 | ✅（有意清空） | rollback 注入时也 `queue.clear()`，语义一致 |
| LIBERO controller interpolator | ✅（无） | LIBERO 未启用 interpolator，`None` |

`cold` 的语义是"新策略实例"：调用 `reset_episode(seed)`、清 chunk；`warm` 不调用 reset，改为恢复 RNG/controller。

---

## 4. 没对齐的部分（按重要性）

### 4.1 adapter 内部 history / latent（最主要）

多数适配器对外只暴露 `reset_episode(seed)` 与 `predict_chunk(obs, instruction)`，runner 无法访问其内部缓冲：

| adapter | 可能持有的内部状态 | 是否被 warm 恢复 |
|---|---|---|
| pi05 / openpi | JAX sampler key（已恢复）；是否还有内部缓存未确认 | 部分 |
| Xiaomi (lerobot) | 观测历史、action queue、归一化缓存 | ❌ |
| VLA-JEPA | latent / 时序上下文 | ❌ |
| DM0.5 / HiMem / FastWAM | 动作 chunk 缓存、视频上下文 | ❌ |
| OpenVLA-OFT | unnorm key、动作队列 | ❌ |
| MolmoAct2 | 无（stateless，已实验验证） | ✅ |

**证据**：warm 与 rollback 逐 case 对比——

| 模型 | rollback 成功 | warm 成功 | 逐 case 一致 |
|---|---:|---:|---|
| MolmoAct2 | 4/8 | 4/8 | **8/8 一致** |
| pi05 | 3/8 | 5/8 | 否 |
| Xiaomi | 1/8 | 3/8 | 否 |
| VLA-JEPA | 1/8 | 3/8 | 否 |
| DM0.5 | 1/8 | 4/8 | 否 |
| OpenVLA-OFT | 3/10 | 2/10 | 否 |
| HiMem | 1/8 | 1/8 | 计数相同，未逐 case 验证 |

结论：warm 的恢复逻辑本身是对的（MolmoAct2 证明），**差异来自各 adapter 未暴露的内部状态**。

### 4.2 观测历史

dump 只保存注入时刻的当前帧，不保存之前 k 帧。对使用帧堆叠的模型，warm 实际是"无历史"，与 rollback 不等价。要补齐需在 adapter 层暴露 history buffer，或在 `predict_chunk` 里接受 `history`。

### 4.3 数值确定性

- JAX：加了 `XLA_FLAGS=--xla_gpu_deterministic_ops` 后同一 case 两次 rollback 完全一致（240/240）。
- torch：多数 adapter 未显式设置 `torch.use_deterministic_algorithms(True)`；`cudnn.deterministic` 只在 Cosmos 里显式设了。跨进程的 torch 模型可能仍有非确定性，影响 warm 对比。

### 4.4 controller 的其他字段

只恢复 `goal_pos/goal_ori`；`relative_ori`、`ori_ref` 仅在启用 interpolator 时使用（LIBERO 未启用）。若换到启用 interpolator 的环境，需要额外保存 `interpolator_pos/ori` 的 `goal/start/step`。

### 4.5 物理 settle

`--dump-state` 在 `settle_after_injection` 之后记录；主表 `settle=0`。若改为 >0，需保证 dump 与 rollback 的 settle 次数一致，否则状态会差几步。

### 4.6 move 对 L0 / 关节目标是"空消融"

L0 把目标恢复到 init，关节目标（如抽屉）也回到 init，此时 `static ≈ base`，不能用来检验"物体构型是否可解"。只有 L1/L2 的 move 是真正的物体消融。

### 4.7 arm 臂的 OOD 性

arm 臂把机械臂放到目标处、物体留在起点，这个组合在真实轨迹里不会出现；它成功或失败都不能单独作为因果证据。当前只作为上界参考。

### 4.8 OpenVLA 的 suite key

4-suite checkpoint 的 unnorm key 需要按 suite 切换，runner 不会调用 `set_suite`；所以 OpenVLA 按 suite 拆成 4 次运行。跨 suite 合并不等于一次性评测，报告里按 case 加权。

### 4.9 Cosmos 的资产

`tokenizer/tokenizer.pth` 实际是 Wan2.1 VAE/mean-std 权重（`COSMOS_VAE_PTH` 可覆盖）。本机已有
`/home/ubuntu/whj/work/ckpt/cosmos_policy/Wan2.1_VAE.pth`，设置该变量即可离线加载；不再依赖 HF。

---

## 5. 如果要"补齐 warm"，需要改哪里

1. 在 `PolicyAdapter` 协议里增加可选方法：
   ```python
   def export_state(self) -> dict: ...     # chunk、history、latent、内部 RNG
   def import_state(self, state: dict) -> None: ...
   ```
2. `_dump_injection_state` 调用 `policy.export_state()`，存 `policy_state.npz/json`。
3. warm 回放时 `policy.import_state(...)`，再 `predict_chunk`。
4. 验收：同 case 的 warm 与 rollback 逐 case 判定一致、步数差 <5%，才算"warm 可信"。
5. 在此之前，**warm 只能作为诊断项**，cold 的"新策略实例"语义不受影响。

---

## 6. 当前可用性矩阵

| 模型 | 状态恢复 | controller | RNG | adapter 内部 | warm 可信 |
|---|---|---|---|---|---|
| MolmoAct2 | ✅ | ✅ | ✅ | 无 | ✅ 8/8 |
| pi05 | ✅ | ✅ | 部分 | 未确认 | ❌ |
| Xiaomi | ✅ | ✅ | 部分 | ❌ | ❌ |
| VLA-JEPA | ✅ | ✅ | 部分 | ❌ | ❌ |
| DM0.5 | ✅ | ✅ | 部分 | ❌ | ❌ |
| HiMem | ✅ | ✅ | 部分 | ❌ | 未验证 |
| OpenVLA-OFT | ✅ | ✅ | 部分 | ❌ | ❌ |
| SmolVLA | ✅ | ✅ | 部分 | ❌ | 未验证（不可测） |
