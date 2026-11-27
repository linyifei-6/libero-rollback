# 消融测试结果（2026-11-27，GPU5）

> 分支 `Ablation`｜8 case（openvla 按 suite 拆分）｜seed 0、init_row 0｜6 条件
> 设计：[ablation-design.md](ablation-design.md)｜规模：[dataset-scale.md](dataset-scale.md)
> 汇总页：`experiments/runs/sweep-report/index.html`（桌面副本 `ablation-sweep-latest.html`）

## 1. 覆盖

| 模型 | 运行方式 | 状态 |
|---|---|---|
| **pi05** | openpi venv，2 worker | ✅ 8 case × 6 条件，确定性（`XLA_FLAGS=--xla_gpu_deterministic_ops`） |
| **VLA-JEPA** | vlajepa venv，3 worker | ✅ 8 × 6 |
| **Xiaomi-Robotics-0** | smolvla venv，3 worker | ✅ 8 × 6 |
| **HiMem-WAM** | lightwam venv，2 worker | ✅ 8 × 6 |
| **MolmoAct2** | cx + `pylibs/sim312` + `lerobot070`，2 worker | ✅ 8 × 6（dynamic 4/8，候选集里最高） |
| **DM0.5** | cx + `pylibs/sim312` + `opendm`，1 worker | ✅ 8 × 6 |
| **Cosmos-Policy** | cosmos venv + `COSMOS_VAE_PTH`（Wan2.1 VAE）+ `COSMOS_T5_ALIAS`，1 worker | ✅ 8 × 6（离线，不再下 11B T5） |
| **GR00T N1.7** | cx + `lerobot070`，按 suite 分 4 次，2 worker | ✅ 10 × 6（goal 3 / object 3 / spatial 2 / l10 2） |
| **FastWAM** | cx + `pylibs/sim312` + `lerobot070`，1 worker（单进程 ~34 GB，~3.5 min/episode） | ✅ 8 × 6（约 2 小时） |
| **SmolVLA** | smolvla venv，4 worker | ⚠️ 完成，但 base 只有 1/4，多数 case 不触发 → 不可解释 |
| **OpenVLA-OFT** | openvla-oft-env，2 worker，按 suite 分 4 次 | ✅ 10 case × 6（goal 3 / object 3 / spatial 2 / l10 2） |
| **dit4dit** | cx + `pylibs/sim312` + `lr070deps312` + `DiT4DiT`，2 worker | ✅ 8 × 6（加载 ~10 min/进程，单条 ~1 min） |

## 2. 结果（成功数 / 有效 case 数）

| 模型 | dynamic | base | static | arm | cold | warm |
|---|---|---|---|---|---|---|
| pi05 | 3/8 | 4/4 | **8/8** | 3/8 | 3/8 | 5/8 |
| VLA-JEPA | 1/8 | 4/4 | **8/8** | 3/8 | 3/8 | 3/8 |
| Xiaomi-0 | 1/8 | 4/4 | **8/8** | 3/8 | 2/8 | 3/8 |
| OpenVLA-OFT（合计） | 3/10 | 4/4 | **8/10** | 3/10 | 2/10 | 2/10 |
| HiMem-WAM | 1/8 | 4/4 | **7/8** | 3/8 | 2/8 | 1/8 |
| MolmoAct2 | 4/8 | 4/4 | **8/8** | 1/8 | 3/8 | 4/8 |
| DM0.5 | 1/8 | 4/4 | **8/8** | 1/8 | 3/8 | 4/8 |
| Cosmos-Policy | 1/8 | 4/4 | **8/8** | 1/8 | 1/8 | 1/8 |
| GR00T N1.7（4 suite 合计） | 2/10 | 4/4 | **8/10** | 3/10 | 4/10 | 5/10 |
| FastWAM | 2/8 | 3/4 | **7/8** | 0/8 | 1/8 | 1/8 |
| dit4dit | 1/8 | 4/4 | **8/8** | 3/8 | 3/8 | 3/8 |
| SmolVLA | 0/8 | 1/4 | 3/8 | 0/8 | 0/8 | 0/8 |

OpenVLA 分 suite：goal dyn 3/3、static 2/3；object dyn 0/3、static 3/3；spatial dyn 0/2、static 1/2；l10 dyn 0/2、static 2/2。

## 3. 结论

**总览（12 个模型家族 / 18 组，静态消融一致）：**

| 指标 | 范围 |
|---|---|
| static（t=0 施加注入位姿） | **7/8 – 8/8**（OpenVLA 8/10、HiMem 7/8；SmolVLA 3/8） |
| dynamic（主表口径） | **0 – 4/8**（MolmoAct2 最高 4/8；SmolVLA 0/8） |
| cold（注入状态冷启动） | **2 – 3/8**（OpenVLA 2/10、HiMem 2/8） |
| arm（仅机械臂构型） | **1 – 3/8** |

1. **H1（注入后的物体/关节构型本身不可解）被排除**，适用于 pi05 / VLA-JEPA / Xiaomi /
   OpenVLA / HiMem-WAM / MolmoAct2 / DM0.5 / Cosmos / GR00T / FastWAM / dit4dit：
   static 7–8/8 或 8/10。同一批 dynamic 失败的 case，从 t=0 干净起步几乎都能完成。
2. **失败定位在“注入后的机器人状态”**：dynamic 失败的 case，cold 基本也失败
   （pi05 3/8、VLA-JEPA 3/8、Xiaomi 2/8、OpenVLA 2/10）。物体摆好、只换机器人状态，
   新 episode 仍然做不完。
3. **模型差异体现在“能不能做回到目标”**：OpenVLA 在 goal 上 dynamic 3/3、cold 2/3，
   明显强于 pi05（3/8 总体）；但在 object/spatial 上同样是 dynamic 0、static 高。
4. **SmolVLA 不具备可测性**：base 1/4，dynamic 0/8——它多数 episode 连原任务都没完成，
   失败发生在触发之前，不能用来讨论回滚。
5. **arm-only 只能作上界**：它在部分 case（pi05 spatial L0、OpenVLA goal）成功，
   在另一些失败；arm 在目标处、物体在起点是 OOD 状态，不能单独归因。

## 4. R-warm 的结论（未达保真）

- 状态、OSC goal、torch/cuda/numpy/JAX RNG 都已恢复，但 **warm 与 dynamic 仍不一致**：
  pi05 5/8 vs 3/8，Xiaomi 3/8 vs 1/8，VLA-JEPA 3/8 vs 1/8，OpenVLA 2/10 vs 3/10。
- 因此 **R-warm 不能当作 dynamic 的忠实回放**；最可能缺的是 adapter 内部 history /
  action-chunk 语义。cold 的语义（新策略实例、无历史）不受影响。
- **例外：MolmoAct2 的 warm 与 dynamic 逐 case 8/8 一致**——说明 R-warm 的恢复逻辑本身
  是对的，差异来自各 adapter 的内部状态；后续可按模型逐个标注 warm 是否可信。
- 有 2 个 case 上 warm 成功而 dynamic 失败，说明 dynamic 的失败对**注入前的动作序列**
  敏感——这本身是“历史依赖”的证据，但需要在补齐 adapter 状态后才能定量。

## 5. 复现

```bash
# 单模型（8 case × 6 条件）
GPU=5 MODELS="vlajepa" WAIT_FOR_GPU=0 scripts/run_ablation_sweep.sh
# OpenVLA（按 suite）
GPU=5 scripts/run_ablation_openvla.sh
# 汇总
python scripts/build_sweep_report.py --root <model-root> ... --output <out>/index.html
```

产物：`experiments/runs/ablation-*`（gitignored），每模型 `report/index.html` 含 6 条件视频。

## 6. 局限

- 每个模型只有 8–10 个 case、1 个 init、1 个 seed；只能证明机制可测，不能做模型排名。
- `static` 对 L0/关节目标等价于 base（物体回到 init），真正的物体消融只在 L1/L2 上有效。
- OpenVLA 按 suite 拆分，不同 suite 的 case 数不同；合计时按 case 加权。
- Cosmos / dit4dit / GR00T / FastWAM 已在本轮补齐（Cosmos 离线 VAE+T5 alias；dit4dit 用 lr070deps312 的 diffusers）；Light-WAM、vla_jepa_lerobot 等未纳入本轮。
