# 正式三 init 主表结果（进行中，2026-11-28）

> 分支 `Ablation`｜协议：B 442 + C 180 × init_row 0/1/2，seed 0，early-stop 开启，无视频
> 根目录：`experiments/formal-3init-20261127-132056`｜实时报告：`experiments/runs/formal-report/`

## 1. 口径

- 每个（模型, init）跑 B 442 + C 180 = 622 条；三 init 共 **1,866 条/模型**，6 模型合计 **11,196**。
- **strict**：剔除 11 条 `revoked ⊄ goal`（pre 4 + t030 both 7）；主表用 strict。
- recovery = 成功恢复被撤销关系的比例（分母为 valid 且 level≠C0 的 rollback case）。
- success = 任务完整完成的比例（同一分母）。
- C 套件里 recovery > success 是设计使然（恢复被撤销关系 ≠ 完成剩余子目标）。
- 区间为 Wilson 95%（见 CSV）。
- **C0 基线**：B 矩阵内每任务 1 条 no-op 对照（共 40 条），按**全部 C0 尝试**统计 success；不能用 `case_valid` 过滤，否则会把“没触发/没做成”的失败排除掉、基线虚高到 100%。

## 2. 已完成三 init 的模型
### pi05

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 28.4% | 27.2% | 28.1% | **27.9%** | 0.63 pp |
| B success | 28.2% | 27.2% | 28.1% | 27.8% | 0.53 pp |
| C recovery | 30.6% | 31.7% | 35.6% | **32.6%** | 2.63 pp |
| C success | 27.8% | 30.6% | 33.3% | 30.6% | 2.78 pp |

### VLA-JEPA

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 17.0% | 15.3% | 14.4% | **15.6%** | 1.33 pp |
| B success | 17.0% | 15.3% | 14.4% | 15.6% | 1.33 pp |
| C recovery | 20.0% | 23.1% | 20.8% | **21.3%** | 1.62 pp |
| C success | 11.7% | 21.4% | 14.5% | 15.8% | 5.01 pp |

### MolmoAct2

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 28.9% | 29.8% | 24.5% | **27.8%** | 2.82 pp |
| B success | 28.6% | 29.8% | 24.5% | 27.7% | 2.77 pp |
| C recovery | 19.4% | 22.9% | 31.6% | **24.7%** | 6.29 pp |
| C success | 19.4% | 21.1% | 29.4% | 23.3% | 5.31 pp |

### DM0.5

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 34.1% | 32.2% | 35.4% | **33.9%** | 1.64 pp |
| B success | 34.1% | 32.2% | 34.9% | 33.7% | 1.41 pp |
| C recovery | 21.7% | 16.2% | 23.9% | **20.6%** | 3.97 pp |
| C success | 21.1% | 14.5% | 20.6% | 18.7% | 3.70 pp |

### OpenVLA-OFT

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 8.9% | 10.1% | 8.0% | **8.9%** | 1.18 pp |
| B success | 8.9% | 10.1% | 8.0% | 8.9% | 1.18 pp |
| C recovery | 2.2% | 5.6% | 3.8% | **3.9%** | 1.70 pp |
| C success | 0.6% | 5.6% | 3.8% | 3.3% | 2.57 pp |

### GR00T N1.7

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 6.7% | 6.6% | 10.8% | **8.0%** | 2.40 pp |
| B success | 6.7% | 6.6% | 10.5% | 8.0% | 2.22 pp |
| C recovery | 1.7% | 2.6% | 3.6% | **2.6%** | 0.99 pp |
| C success | 0.0% | 2.0% | 0.6% | 0.9% | 1.01 pp |

结论：**B 的结果对 init 稳定（pi05 ±0.6、VLA-JEPA ±1.3、MolmoAct2 ±2.8、DM0.5 ±1.6、OpenVLA ±1.2、GR00T ±2.4 pp）**；C 的 init 方差普遍大于 B（MolmoAct2 ±6.3、DM0.5 ±4.0、pi05 ±2.6、OpenVLA ±1.7、VLA-JEPA ±1.6、GR00T ±1.0 pp）。论文主表里 C 必须报三 init 的区间，不能只报单 init。

### 六模型横向对比（三 init 均值）

| 模型 | C0 baseline | B recovery | C recovery | C success |
|---|---:|---:|---:|---:|
| **DM0.5** | 99.2% | **33.9% ± 1.6** | 20.6% ± 4.0 | 18.7% ± 3.7 |
| pi05 | 95.8% | 27.9% ± 0.6 | **32.6% ± 2.6** | **30.6% ± 2.8** |
| MolmoAct2 | 100% | 27.8% ± 2.8 | 24.6% ± 6.3 | 23.3% ± 5.3 |
| VLA-JEPA | 95.0% | 15.6% ± 1.3 | 21.3% ± 1.6 | 15.8% ± 5.0 |
| OpenVLA-OFT | 96.7% | 8.9% ± 1.2 | 3.9% ± 1.7 | 3.3% ± 2.6 |
| GR00T N1.7 | 92.5% | 8.0% ± 2.4 | 2.6% ± 1.0 | 0.9% ± 1.0 |

### C0 baseline（B 套件 no-op 对照，40 条/init）

| 模型 | C0 init0 | init1 | init2 | C0 均值 | B recovery 均值 | Δ（recovery − C0） |
|---|---:|---:|---:|---:|---:|---:|
| DM0.5 | 100% | 97.5% | 100% | **99.2%** | 33.9% | **−65.3 pp** |
| MolmoAct2 | 100% | 100% | 100% | **100%** | 27.8% | −72.2 pp |
| pi05 | 95.0% | 95.0% | 97.5% | **95.8%** | 27.9% | −67.9 pp |
| OpenVLA-OFT | 92.5% | 100% | 97.5% | **96.7%** | 9.0% | −87.7 pp |
| VLA-JEPA | 92.5% | 95.0% | 97.5% | **95.0%** | 15.6% | −79.4 pp |
| GR00T N1.7 | 92.5% | 90.0% | 95.0% | **92.5%** | 8.0% | −84.5 pp |

读法：**所有模型的 C0 都在 92–100%**，即“不注入时基本都会做”；同一批任务注入后 recovery 只剩 7–34%。这条落差就是 benchmark 的核心信号，且不是“模型本来不会做”。

注意：C0 的分母是 40 条全量 C0 尝试（含未触发/未完成），不是 valid 子集；如果按 `case_valid` 过滤会得到虚高的 100%。

## 3. 完成情况

**6 个模型 × 3 init 全部完成：11,196 / 11,196 episodes，无 OOM、无报错。**
所有模型都按同一 B 442 + C 180 协议、seed 0、early-stop，strict 口径。

## 4. 三 init 补充消融（GPU4，8 case × 6 臂 × init 0/1/2）

运行目录：`experiments/runs/ablation-3init-20261129-030127/`，4 个模型 × 3 init，每格成功数/总数（8 case/init，合计 24）。

| 模型 | rollback | move | arm | cold | warm | base |
|---|---:|---:|---:|---:|---:|---:|
| pi05 | 5/24 | **22/24** | 8/24 | 9/24 | 8/24 | 12/12 |
| MolmoAct2 | 6/24 | **24/24** | 4/24 | 7/24 | 6/24 | 12/12 |
| VLA-JEPA | 5/24 | **21/24** | 5/24 | 9/24 | 8/24 | 12/12 |
| DM0.5 | 7/24 | **23/24** | 6/24 | 11/24 | 13/24 | 12/12 |

结论：

1. **move 在三 init 下是 21–24/24**，与主表“物体构型不是瓶颈”完全一致；
2. rollback / cold / arm 在 8-case 规模上波动大（5–13/24），说明 **8 case × 3 init 仍不足以给消融做显著性**，需要 120 条分层子集；
3. warm 依旧不能复现 rollback（DM0.5 warm 13/24 vs rollback 7/24），支持“warm 仅作诊断、不进主结论”。

## 5. 与 8-case 消融的一致性

| 模型 | 8-case rollback | B·init0 strict | 方向 |
|---|---:|---:|---|
| MolmoAct2 | 4/8 | 28.9% | 最高 |
| pi05 | 3/8 | 28.4% | 次高 |
| VLA-JEPA | 1/8 | 17.0% | 中 |
| OpenVLA-OFT | 3/10 | 8.9% | 低（objective 段占比不同） |

小样本消融与全量主表的**排序方向一致**，说明 8-case 子集可用于机制判断，但不能用于最终排名。

## 6. 复现

```bash
GPU=5 MODELS="pi05"   ROOT_BASE=<root> scripts/run_formal_3init.sh
GPU=4 MODELS="molmoact2" ROOT_BASE=<root> scripts/run_formal_3init.sh
python scripts/build_formal_report.py --root <root> --output experiments/runs/formal-report/index.html
```

## 7. 局限

- 只覆盖 6 个可稳定运行的模型；FastWAM / dit4dit / Cosmos / HiMem 等只有 8-case 消融，没有三 init 主表。
- 三 init 是官方 50 个初始状态的前三个（init_row 0/1/2），不是随机抽样；seed 固定 0，未估计采样噪声。
- strict 口径剔除 11 条 `revoked ⊄ goal`；它们单列为前置条件 case，不能与主表混排。
- C 套件 recovery > success 是设计使然（恢复被撤销关系 ≠ 完成剩余子目标），两者必须分开报。
- 正式主表关闭视频以保吞吐；视频审核需用相同参数重跑（B/C 均可复现）。
- OpenVLA、GR00T 按 suite 拆分运行，跨 suite 合并不是单次评测。

## 8. 第二批三 init（其他模型，进行中）

根目录：`experiments/formal-3init-2-20261129-130623`，2026-11-29 13:06 启动。

### xiaomi-0（已完成三 init）

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 13.3% | 12.7% | 11.3% | **12.5%** | 1.04 pp |
| B success | 13.3% | 12.7% | 11.3% | 12.5% | 1.04 pp |
| C recovery | 5.1% | 0.6% | 2.2% | **2.6%** | 2.30 pp |
| C success | 4.0% | 0.6% | 0.0% | 1.5% | 2.15 pp |
| C0 baseline | 92.5% | 95.0% | 97.5% | **95.0%** | — |

结论：B 稳定（±1.0 pp）、C 不稳（±2.3 pp）；B 12.5% 低于 DM0.5/pi05/MolmoAct2，C 2.6% 接近 OpenVLA/GR00T。


### dit4dit（已完成三 init）

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 10.7% | 9.8% | 8.3% | **9.6%** | 1.20 pp |
| C recovery | 11.0% | 2.2% | 3.9% | **5.7%** | **4.60 pp** |
| C0 baseline | 97.5% | 97.5% | 95.0% | **96.7%** | — |

结论：B 稳定（±1.2 pp），但 **C 的 init 方差是全部模型里最大的（±4.6 pp）**；且 init0 上 C > B（11.0% vs 10.7%）。


### fastwam（已完成三 init）

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 9.0% | 6.1% | 8.1% | **7.7%** | 1.31 pp |
| C recovery | 8.0% | 6.4% | 4.5% | **6.3%** | 1.42 pp |
| C0 baseline | 77.5% | 90.0% | 82.5% | **83.3%** | — |

**注意：fastwam 的 C0 只有 83.3%（77.5/90.0/82.5），是全部模型里最低的**——它连不注入的原任务都不稳，
recovery 数字的解释力弱于其他模型，主表里单独标注。

### 进行中（截至 13:00）

| 模型 | 进度 | 备注 |
|---|---|---|
| cosmos | init0 完成；init1 · B 106/442 | B·init0 ~10.8% |
| himem | B·init0 69/442（12:24 启动） | 2 worker，独占 GPU4 |

| smolvla | watcher 等待 | xiaomi/cosmos/dit4dit/himem 完成后自动启动 |
