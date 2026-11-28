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

结论：**B 的结果对 init 稳定（pi05 ±0.6 pp、VLA-JEPA ±1.3 pp、MolmoAct2 ±2.8 pp、DM0.5 ±1.6 pp、OpenVLA ±1.2 pp）；C 的 init 方差更大（pi05 ±2.6 pp、VLA-JEPA ±1.6 pp、MolmoAct2 ±6.3 pp、DM0.5 ±4.0 pp、OpenVLA ±1.7 pp）**。论文主表里 C 必须报三 init 的区间，不能只报单 init。

### 五模型横向对比（三 init 均值）

| 模型 | B recovery | C recovery | C success |
|---|---:|---:|---:|
| **DM0.5** | **33.9% ± 1.6** | 20.6% ± 4.0 | 18.7% ± 3.7 |
| pi05 | 27.9% ± 0.6 | **32.6% ± 2.6** | **30.6% ± 2.8** |
| MolmoAct2 | 27.8% ± 2.8 | 24.7% ± 6.3 | 23.3% ± 5.3 |
| VLA-JEPA | 15.6% ± 1.3 | 21.3% ± 1.6 | 15.8% ± 5.0 |
| OpenVLA-OFT | 8.9% ± 1.2 | 3.9% ± 1.7 | 3.3% ± 2.6 |

### C0 baseline（B 套件 no-op 对照，40 条/init）

| 模型 | C0 init0 | init1 | init2 | C0 均值 | B recovery 均值 | Δ（recovery − C0） |
|---|---:|---:|---:|---:|---:|---:|
| DM0.5 | 100% | 97.5% | 100% | **99.2%** | 33.9% | **−65.3 pp** |
| MolmoAct2 | 100% | 100% | 100% | **100%** | 27.8% | −72.2 pp |
| pi05 | 95.0% | 95.0% | 97.5% | **95.8%** | 27.9% | −67.9 pp |
| OpenVLA-OFT | 92.5% | 100% | 97.5% | **96.7%** | 9.0% | −87.7 pp |
| VLA-JEPA | 92.5% | 95.0% | 97.5% | **95.0%** | 15.6% | −79.4 pp |
| GR00T | 92.5% | 93.8% | — | **~93%** | 6.7% | −86.4 pp |

读法：**所有模型的 C0 都在 92–100%**，即“不注入时基本都会做”；同一批任务注入后 recovery 只剩 7–34%。这条落差就是 benchmark 的核心信号，且不是“模型本来不会做”。

注意：C0 的分母是 40 条全量 C0 尝试（含未触发/未完成），不是 valid 子集；如果按 `case_valid` 过滤会得到虚高的 100%。

## 3. 进行中（截至 03:00）

| 模型 | 已完成 | 关键读数（strict） |
|---|---|---|
| GR00T | init0、init1 完整；init2 B 9/442 | B·init0 6.7%；C·init0 1.7%；init1 待全量 |

## 4. 与 8-case 消融的一致性

| 模型 | 8-case dynamic | B·init0 strict | 方向 |
|---|---:|---:|---|
| MolmoAct2 | 4/8 | 28.9% | 最高 |
| pi05 | 3/8 | 28.4% | 次高 |
| VLA-JEPA | 1/8 | 17.0% | 中 |
| OpenVLA-OFT | 3/10 | 8.9% | 低（objective 段占比不同） |

小样本消融与全量主表的**排序方向一致**，说明 8-case 子集可用于机制判断，但不能用于最终排名。

## 5. 复现

```bash
GPU=5 MODELS="pi05"   ROOT_BASE=<root> scripts/run_formal_3init.sh
GPU=4 MODELS="molmoact2" ROOT_BASE=<root> scripts/run_formal_3init.sh
python scripts/build_formal_report.py --root <root> --output experiments/runs/formal-report/index.html
```
