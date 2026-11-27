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

## 2. 已完成模型：pi05（三 init 全齐）

| 阶段 | init0 | init1 | init2 | 均值 | 标准差 |
|---|---:|---:|---:|---:|---:|
| B recovery | 28.4% | 27.2% | 28.1% | **27.9%** | 0.63 pp |
| B success | 28.2% | 27.2% | 28.1% | **27.8%** | 0.57 pp |
| C recovery | 30.6% | 31.7% | 35.6% | **32.6%** | 2.63 pp |
| C success | 27.8% | 30.6% | 33.3% | **30.6%** | 2.42 pp |

结论：**B 的结果对 init 极稳（±0.6 pp）；C 的 init 方差更大（±2.6 pp）**，主表报告时应给 C 的三 init 区间，不能只报单 init。

## 3. 进行中（截至 05:00）

| 模型 | 已完成 | 关键读数（strict） |
|---|---|---|
| VLA-JEPA | init0、init1 完整；init2 B 242/442 | B 17.0 / 15.3%；C 20.0 / 23.1% |
| MolmoAct2 | init0 完整；init1 B 317/442 | B·init0 28.9%；C·init0 19.4% |
| OpenVLA-OFT | init0 完整；init1 B 15/442 | B·init0 8.9%；C·init0 2.2% |
| DM0.5 | init0 B 83/442 | 部分值偏 goal，暂不引用 |
| GR00T | 未开始 | — |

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
