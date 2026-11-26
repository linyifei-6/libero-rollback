# 消融冒烟结果（pi05，2026-11-26，GPU5）

> 运行目录：`experiments/runs/ablation-smoke-20261126-235233/`（gitignored）
> 代码：分支 `Ablation` @ `1f9dd1c`｜模型：pi05（openpi，replan=5）｜seed=0、init_row=0
> 设计：[ablation-design.md](ablation-design.md)｜规模：[dataset-scale.md](dataset-scale.md)

---

## 1. 设置

- 8 个 case：goal/object/spatial 各 1 个 L0，l10 s1/s2 L0，object L1-d06、object L2-r30、spatial L1-d06。
- 5 个条件，全部同 `(case, init_row=0, seed=0)`：

| 条件 | 含义 |
|---|---|
| dynamic | 主表口径：完成后注入，继续跑 |
| base | 同一任务的 C0（无注入） |
| static | t=0 就写入注入后的物体/关节位姿 |
| arm | t=0 只把机械臂放到注入时刻的关节构型（物体在 init） |
| cold | 从注入后的完整 `sim_state` 冷启动（新 episode、清 action chunk） |

- 4 个 worker 并行（`XLA_PYTHON_CLIENT_ALLOCATOR=platform`，每进程约 7 GB），`--video`。

## 2. 结果

| case | dynamic | static | arm | cold |
|---|---|---|---|---|
| goal-t000 g L0 | ✅ 581 | ✅ 208 | ✅ 62 | ✅ 66 |
| object-t000 g L0 | ❌ 749 | ✅ 181 | ❌ 600 | ❌ 600 |
| spatial-t000 g L0 | ✅ 171 | ✅ 82 | ❌ 600 | ✅ 59 |
| l10-t000 s1 L0 | ❌ 838 | ✅ 226 | ❌ 600 | ❌ 600 |
| l10-t000 s2 L0 | ❌ 835 | ✅ 221 | ❌ 600 | ❌ 600 |
| object-t000 g L1-d06 | ❌ 747 | ✅ 192 | ❌ 600 | ❌ 600 |
| object-t000 g L2-r30 | ❌ 748 | ✅ 148 | ❌ 600 | ❌ 600 |
| spatial-t000 g L1-d06 | ✅ 214 | ✅ 76 | ✅ 56 | ✅ 130 |

汇总：**dynamic 3/8 · base 4/4 · static 8/8 · arm 2/8 · cold 3/8**。
（数字为 episode 步数；❌ 均为 600 步修复/回放预算用尽。）

## 3. 读法

1. **H1（物体构型本身不可解）被排除**：static 8/8，包括 dynamic 失败的 5 个 case。
   同样被注入后的物体位姿，从 t=0 干净起步都能完成 → 失败不是"这个构型不会做"。
2. **失败集中在"注入后的机器人状态"**：dynamic 失败的 5 个 case，cold 也全部失败
   （arm 也全失败）。即：把同一状态的物体摆好、只换机器人状态，新 episode 仍然做不完。
3. **spatial L0 是个反例，说明 arm-only 不能单独作为因果探针**：
   dynamic ✅、cold ✅，但 arm ❌。原因是 arm-only 把物体留在起点、机械臂放在目标处，
   是一个策略从未见过的 OOD 状态；它失败不能反推"机械臂构型导致回滚失败"。
   论文里 arm-only 只能作为上界参考，主证据用 static vs cold 的对照。
4. **spatial L1 全部通过**（含 dynamic）→ 6 cm 平移对 pi05 不构成回滚失败，说明 L1 并非
   对所有任务都难；主表需要按套件/族分层报告，不能只看总体。

## 4. 工程教训（都已修）

1. **`CUDA_VISIBLE_DEVICES=5` 不一定等于 `nvidia-smi` 的 index 5**。CUDA 默认
   `FASTEST_FIRST` 排序，第一次冒烟实际跑在了 bus 01（V100）上。修法：同时设
   `CUDA_DEVICE_ORDER=PCI_BUS_ID`。
2. **XLA BFC 池按"当前可用显存"分配**，同卡第二个 pi05 进程池会变小并在加载时 OOM。
   改用 `XLA_PYTHON_CLIENT_ALLOCATOR=platform` 后每进程约 7 GB，4 worker 稳定。
3. **回放/arm 后必须 `controller.reset_goal()`**。`set_init_state` 只改 qpos/qvel，
   OSC 的 goal 仍停在 init；不重置会在第一步把机械臂拉回起点，导致 arm/cold 假失败。
   第一版冒烟（23:34）就是被这个 bug 污染的，已作废。

## 5. R-warm 冒烟（2026-11-27 01:27）

运行目录 `experiments/runs/rwarm-20261127-012734/`，2 个 case（goal L0 成功型、object L0 失败型）。

| case | dynamic | R-warm | 判定一致 |
|---|---|---|---|
| b-goal-t000-g-l0 | 成功（注入后 63 步） | 成功（73 步） | ✅ |
| b-object-t000-g-l0 | 失败（600 步窗口） | 失败（600 步） | ✅ |

- 2/2 判定复现；**不是逐步位精确**（73 vs 63），说明回放的状态/采样恢复还有细微偏差，
  但作为"管线保真度自检"已经可用。
- R-warm 恢复的内容：`sim_state` + `ctrl` + `qacc_warmstart` + OSC `goal_pos/goal_ori`
  + torch/cuda/numpy RNG + JAX `_rng`（pi05）；且**不调用** `reset_episode`。
- 若逐步精确是硬要求，下一步需要在 dump 时记录每次 `infer` 的输入/输出并比对第一段
  chunk；当前结论不受影响（cold 只看判定，不看步数）。

## 6. 下一步

- 实现 **R-warm**（恢复 action chunk + 历史 + RNG），作为回放保真度自检：
  它应复现 dynamic 的判定。
- 消融扩到 **120 条分层子集 × 3–5 个模型**；当前只证明机制可测，不能下模型结论。
- `static` 目前复用 `--static-init`，只覆盖 L0/L1/L2 的精确目标位姿；对 joint 目标
  （如抽屉）static 等价于 base，需要在报告里标注。
- 视频与逐 case 对照见 `report/index.html`。

## 6. 复现

```bash
# 同一组 case（8 条），自动跑完 5 个条件并生成报告
GPU=5 MAX_PARALLEL=4 \
CASES_OVERRIDE="b-goal-t000-g-l0 b-object-t000-g-l0 b-spatial-t000-g-l0 \
b-l10-t000-s1-l0 b-l10-t000-s2-l0 b-object-t000-g-l1-d06 \
b-object-t000-g-l2-r30 b-spatial-t000-g-l1-d06" \
C0_CASES_OVERRIDE="b-goal-t000-c0 b-object-t000-c0 b-spatial-t000-c0 b-l10-t000-c0" \
bash scripts/run_ablation_smoke.sh
```
