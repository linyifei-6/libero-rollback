# 测试集规模设计（Lite / Standard / Full）

> 状态：**定稿**（2026-11-26）｜口径：数据集对齐口径（"口径二"），init 数量作为乘法因子
> 关联：[ablation-design.md](ablation-design.md)、`reports/EVALUATION-ANALYSIS.md` §11–§13、`dataset/manifest.yaml`

---

## 0. 一句话

三档不是三个数据集，而是**同一个矩阵的三种覆盖率**；论文主表用 **Standard × I=3**：

```
Standard = B 442 + C 180 = 622 case/init
         × 3 个官方 init（init_row 0/1/2）
         = 1,866 episodes/模型
```

成本约 **23 GPU·h/模型**（45 s/case），10 个模型约 233 GPU·h。

---

## 1. 计数的原子：每格 8 条

每个（底座任务 × 触发时机）单元固定 8 条：

| 扰动族 | 条数 | 内容 |
|---|---:|---|
| `C0` | 1 | no-op 对照（同样 delay、不撤销） |
| `L0` | 1 | 复原到 episode 初始位姿 |
| `L1` | 3 | 平移参数族（如 2/5/10 cm） |
| `L2` | 3 | 旋转/复合族（如 15/45/90°，或转+移） |

```
cases = 底座任务数 × 时机数 × 8
```

- **L0/L1/L2 不是难度阶梯**：三者相对完成态都很远，变的是"复原目标是否落在策略见过的构型上"
  （L0 = t=0 见过；L1/L2 没见过）。论文写"熟悉度 / 离流形程度"，不写"难度递增"。
- 每条 case 必须记录实测 `Δtranslation_m` 与 `Δangle_rad`（含轴），否则三档无法排序。

---

## 2. 四个套件（当前矩阵）

| 套件 | 角色 | 底座 | case | 说明 |
|---|---|---|---:|---:|
| **A** | 参照原点：无扰动 | 40 任务 | 40 | LIBERO 原始，1 episode/task |
| **B** | 完成后撤销（completion rollback） | 40 任务 | 442 | 402 rollback + 40 C0 |
| **C** | 执行中撤销（in-execution rollback） | libero_10 | 180 | 3 窗口 × 2 水平（L0/L1） |
| **D** | 组合 + 撤销 | 20 结构 | 704 | intact 176 + rollback 528（全部 L0） |

当前总数 **1,366**（A 40 / B 442 / C 180 / D 704）。B 的组成（实测）：

| 族 | 条数 |
|---|---:|
| `g`（唯一 goal 原子） | 211 |
| `s1`（多目标第 1 子目标） | 60 |
| `s2`（多目标第 2 子目标） | 57 |
| `both`（恰两个谓词） | 70 |
| `pre`（前置条件，非 goal） | 4 |
| `c0`（对照） | 40 |

> `pre`(4) 与 t030 的 `both`(7) 共 11 条不满足 `revoked ⊆ goal`，主表应剔除或单列为
> "前置条件恢复率"；口径见 `reports/EVALUATION-ANALYSIS.md` §12。

---

## 3. 三档定义

| 档位 | 组成 | case/init | I=1 | **I=3** | I=5 | 精度（I=3，p≈0.1–0.2） |
|---|---|---:|---:|---:|---:|---|
| **Lite**（迭代/冒烟） | B-L0 60 + C-L0 27 + C0 40 | 127 | 127 | **381** | 635 | ±6–7 pp |
| **Standard**（主表） | B 442 + C 180 | 622 | 622 | **1,866** | 3,110 | B ±2.4–4.4、C ±5.8、单套件 ±5–10 |
| **Full**（终稿） | + D-intact 176 + D-rollback 528 | 1,326 | 1,326 | **3,978** | 6,630 | D 单窗口 ±8–10 pp |

成本（45 s/case）：

| 档位 | I=1 | I=3 | I=5 |
|---|---:|---:|---:|
| Lite | 1.6 GPU·h | 4.8 | 7.9 |
| Standard | 7.8 | **23.3** | 38.9 |
| Full | 16.6 | **49.7** | 82.9 |

**推荐**：主表 Standard × I=3；100 条分层子集做 I=5 + seed 0/1 的稳定性检查；D 保持 I=1 单独成节。

### 论文里的写法

> We evaluate each model on 622 rollback episodes per initial state, using three of the 50
> official initial states per task (init rows 0–2), for 1,866 episodes per model. Every
> rollback episode is a single deterministic state intervention; CIs are reported at the
> case level (Wilson) and at the task level (cluster bootstrap over the 40 tasks).

---

## 4. init / seed / trial：三个概念不能混

代码位置：`src/libero_rollback/runner.py`（`load_init_row` → `env.set_init_state`，
`env.seed`，`policy.reset_episode`）。

| 概念 | 控制什么 | 改变初始状态吗 | 对应官方口径 |
|---|---|---|---|
| **init_row** | 官方 `.pruned_init` 的第 i 行，`[time, qpos, qvel]`：物体位姿、关节角、机械臂关节构型 | **是**（整个初始世界） | "50 trials/task" 里的第 i 个 trial |
| **seed** | `env.seed()` + 策略 RNG（动作采样噪声） | **否** | 一般固定为 0 |
| **trial** | 一次 episode = `(case, init_row, seed)` | — | 一次 rollout |

推论：

1. **官方 50 trials/task = 50 个 init_row，每个跑一次**，seed 固定。trial ≈ init，不是"同一起点跑 50 遍"。
2. **确定性策略换 seed 结果完全一样**；seed 不能当重复次数。
3. **seed 不是独立样本**（同 init 共享初始状态，方差被低估）；**init_row 才是抽样单位**。
4. **init 只解决 task 内部方差**。B 的 442 条仍来自 40 个任务，独立单位是 task，
   所以必须报 **task-cluster bootstrap**，case 级 Wilson 只作参考。

实现上 I=3 = 三个 `--init-row 0/1/2` 的独立进程（各自 output 目录），可以完全并行。

---

## 5. C0 的双重身份（重要，别写成"配对基线"）

| 用途 | 是否成立 | 说明 |
|---|---|---|
| B 的 trigger / valid 分母 | ✅ | B 在 `all_done` 后注入；C0 成功 ⟺ 触发 |
| B 的"配对 base" | ❌ **退化** | 进入恢复率分母的 B case，base 必然 = 1，Δ = 1 − recovered |
| C 的配对 base | ✅ | C 在执行中注入，base 可能失败；同一 `(l10 任务, init)` 的 intact 运行可复用 |
| Static 的配对 base | ✅ | static 从 t=0 施加扰动，与 base 同起点 |
| ITT 口径的分母 | ✅ | `recovered / 期望 case 数`，配合 trigger 率一起报 |

**C0 数量 = 40 任务 × I**，一份数据三用（trigger / C 配对 / static 配对），不需要为每条
rollback case 另跑 base。

---

## 6. 与 Plus / PRO / MAX 的规模对比

| 协议 | 底座 | 规模/模型 | 计数单位 |
|---|---|---|---|
| LIBERO 官方 | 40 任务 | 50 trials/task = 2,000 episodes | episode |
| LIBERO-Plus | 40 任务 | 10,030 扰动 case（spatial 2,402 / object 2,518 / goal 2,591 / L10 2,519） | 扰动定义 |
| LIBERO-PRO | 40 任务 | 160 扰动设置（4 类 × 40），reset 时单扰动 | 设置 |
| LIBERO-MAX（Max） | 40 任务 | 8,000 对 = 16,000 rollout（5,600 Plus 派生 + 2,400 PRO 派生） | Base/Dynamic 配对 |
| LIBERO-MAX（Lite） | 40 任务 | 800 对 = 1,600 rollout | 配对 |
| **本仓 Standard × I=3** | 40 任务 | **1,866 episode**（+ C0 120） | episode |

三点必须写进论文：

1. **单位不同**：MAX 的 8,000 是配对（每对 2 次 rollout），我们是单 episode；按 rollout 算
   Standard×I=3 的 1,866 约等于 MAX-Lite 的 1,600，约为 MAX（16,000 rollout）的 **1/9**。
   单条更贵（注入 + 600 步修复窗口），且多测了 C 的时机维度。
2. **配对结构不同**：MAX 是 reset 时扰动，base/dynamic 都从 t=0 跑，配对有意义；
   我们的 B 是完成后注入，base 是前置条件——这也是为什么我们要单独做 Static 消融。
3. **Plus 的 10,030 / PRO 的 160 是扰动定义数**，不是每模型 trial 数，不能与 episode 直接比。

---

## 7. 落地清单

- [ ] `--init-row 0/1/2` 三个进程各自 output：`runs/scale-<model>-std-i{0,1,2}/`
- [ ] 主表剔除 `pre` 与 t030 `both`（或单列）
- [ ] 同时报 **条件口径**（valid 内 Recovery）与 **ITT 口径**，附 trigger 率
- [ ] CI：case 级 Wilson + task 级 cluster bootstrap
- [ ] Lite 保留 C0 40 条（Δ 基线），否则 Lite 无法算 Δ
- [ ] D 按窗口分别报（early/mid/later），不合并成单一 D 数字
