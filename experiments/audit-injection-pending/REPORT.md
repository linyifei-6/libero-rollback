# 注入破坏 pending 目标 —— 13 模型主表横向排查（2026-12-02）

## 问题

l10 t033 的 **s2** case：注入只改抽屉关节（开抽屉以破坏 `(Close drawer)`），但开抽屉同时可能把碗推出抽屉，破坏 **pending** 目标 `(In bowl drawer)`。这类 episode 的目标已不可能完成，却被判为 `case_valid=True`，从而进入主表分母。

判定逻辑原先只检查：

- 注入前 revoked 关系为真；
- 注入后 revoked 关系为假；
- 无穿透、零速度、（pre 目标）goal preserved。

**没有检查 pending 目标是否仍为真**。

## 排查结果（B 阶段，13 模型 × 3 init）

| 项 | 数量 |
|---|---:|
| pending 被注入破坏的 case-episode | **119** |
| 其中 `case_valid=True`（错误计入） | **39** |
| 涉及 unique case | **10** |
| C 阶段同类问题 | **0**（`s2_undisturbed_by_injection` 全部为真） |

被错误计入的 10 个 case：

| case | 次数 | 说明 |
|---|---:|---|
| `b-l10-t033-s2-l0` | 19 | 原问题 |
| `b-l10-t033-s2-l1-d03` | 3 | 原问题 |
| `b-l10-t033-s2-l1-d06` | 3 | 原问题 |
| `b-l10-t193-s1-l0` | 2 | 同类：注入 s1 时破坏 s2 |
| `b-l10-t193-s1-l1-d03/d06/d10` | 6 | 同上 |
| `b-l10-t193-s1-l2-r30/r60/r90` | 6 | 同上 |

按模型（valid=True 的 case-episode 数）：

| 模型 | 数 |
|---|---:|
| DiT4DiT | 8 |
| HiMem-WAM | 8 |
| Cosmos | 7 |
| Light-WAM | 3 |
| GR00T / VLA-JEPA / Xiaomi | 2 / 2 / 2 |
| 其余各 1 | — |

## 对指标的影响

这 39 条全部是 `recovered=False`，剔除后 B recovery 变化 **≤ +0.1 pp**（四舍五入到一位小数时个别模型从 27.9→28.0、9.6→9.7、11.6→11.7、10.8→10.9）；C 指标完全不变。影响小，但口径必须修正。

## 修复

1. `scripts/build_formal_report.py`：新增 `pending_broken()`，`case_valid=True` 但 pending 被破坏的 episode 不计入 valid（C0 豁免）。三份正式报告已重新生成。
2. `src/libero_rollback/runner.py`：`perturbed_ok` 增加 `_pending_ok` 检查，后续运行会直接判 `case_valid=False`。
3. `scripts/audit_injection_pending.py`：可复现的横向排查工具。

## 产物

- 逐例清单：`experiments/audit-injection-pending/pending-broken.csv`
- 提交：`992207e`
