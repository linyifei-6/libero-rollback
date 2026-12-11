# ReAnchor 模块与运行方式

恢复方法作为 `experiments/reanchor` 下的独立策略适配器接入 LIBERO-Rollback 的 AC 和 IE 评测入口。评测器负责生成扰动和统计整任务结果。恢复模块只收到原指令、场景与腕部图像、机械臂与夹爪读数以及上一步实际下发的动作。控制器每次返回一个动作，冻结策略仍按自己的动作块预测，交接时清空旧动作块并重置策略。

| 模块 | 运行职责 |
|---|---|
| `model.py` | 大模型通过 `detect` 比较图像、判断已成立的关系是否丢失并指出对象，通过 `select_anchor` 排序给定的历史帧和 Start。 |
| `gated_policy.py`、`memory.py` | 用固定相机筛查变化，定期对照历史观测，复核异常。根据夹爪动作历史生成候选，保存各帧实测位姿。评测器在首个目标谓词成立时只发出检测开放信号。 |
| `clearance_policy.py`、`execution.py`、`controller.py` | 本地控制器按预算调度回退，用末端位姿和夹爪读数计算每步动作，核实到达后把原始整任务指令交回冻结策略。 |
| `skills.py`、`subgoal_policy.py` | 早期实验组件。当前双接口运行路径中，模型只输出异常判断和锚点排序。 |

## 后端选择

- `--backend vlm` 启动时可读取 Windows 主机的 Codex provider 配置。本机的 `configs/reanchor-vlm.local.toml` 只保存 `provider_config` 文件路径，已加入 Git 忽略列表。模型名、地址、协议和 Bearer 凭据从该文件引用的活动 provider 读取。Responses 接口支持带图请求和流式完成事件。更换密钥后重新启动即可。
- 要显式指定配置文件，设置 `REANCHOR_VLM_CONFIG`。它优先于其余环境变量，其次是三项环境配置，最后是项目本机配置。原有 Chat Completions 接入方式从环境读取 `REANCHOR_VLM_URL`（完整 HTTPS 多模态 Chat Completions 端点）、`REANCHOR_VLM_MODEL` 和 `REANCHOR_VLM_API_KEY`。每次请求同时发送帧号、JPEG 和结构化上下文。响应须为 JSON 对象。密钥仅用于 Authorization 请求头。
- `--backend local --factory your_module:make_backend` 调用本地零参数工厂。返回对象提供 `detect` 和 `select_anchor` 两个方法，图像参数是帧号到 JPEG 字节的映射。JSON Schema 定义在 `model.SCHEMAS`。可在同一接口接入后续训练的小模型。
- `--backend unknown` 在无密钥时始终返回未知，用于检查从仿真到控制动作的连接。测试中的脚本化后端另行覆盖实际恢复分支。

在项目根目录的相应仿真／策略环境运行。每次运行使用独立输出目录。

```bash
PYTHONPATH=experiments:src python -m reanchor \
  --protocol AC --case b-goal-t000-c0 --backend unknown --policy none \
  --max-steps 6 --output runs/reanchor-ac-smoke

PYTHONPATH=experiments:src python -m reanchor \
  --protocol IE --case d-l10-t000-early-l0 --backend unknown --policy none \
  --max-steps 6 --output runs/reanchor-ie-smoke
```

真实推理时，选择上述一种配置方式，切换到对应冻结策略的 Python 环境，指定 `--backend vlm --policy <策略> --checkpoint <权重目录>`，并选取处理组用例。每回合的 `reanchor.jsonl` 记录观测、推理耗时、候选、交接、技能和回退事件。相邻的 `summary.json` 和 `trace.jsonl` 由原评测器写入，可据两路事件核对触发延迟和真实结局。

## 逐次 VLM 调用记录

使用 `--backend vlm` 时，每个回合在 `reanchor.jsonl` 旁生成 `api-calls.jsonl`，每次中转站请求结束即追加一行。直接在 Python 中调用 `VisionBackend` 默认写入当前目录下的 `runs/reanchor-api/api-calls.jsonl`。

| 字段 | 含义 |
|---|---|
| `call_id`、`started_at`、`step` | 单次请求标识、UTC 开始时间和发起调用的机器人控制步 |
| `model`、`wire_api`、`method` | 配置的模型、接口协议和 `observe` 或 `propose` |
| `input_tokens`、`output_tokens`、`total_tokens` | 中转站报告的输入、输出和总量。若仅缺总量且输入输出均齐全，总量取两项之和 |
| `cached_tokens`、`reasoning_tokens` | 服务端可选明细，分别包含在输入和输出中 |
| `elapsed_seconds` | 客户端从发起 HTTP 请求到读取完整响应并解析模型 JSON 的墙钟秒数。包含网络等待 |
| `status`、`http_status`、`error_type` | 请求及 JSON 解析的结局、HTTP 状态码和异常类型。控制器后续的业务校验可对照同一步的 `reanchor.jsonl` |

超时、拒绝和流中断也写入一行。用量缺失记为 `null`，服务端明确返回的零保留为 `0`。日志仅保存调用元数据。

## 实现范围

当前单例每 5 步保存历史帧，检测开放后结合画面变化与定期复核发起判断。确认后，大模型在本地给出的帧编号内排序。由端侧控制器执行张爪、抬高、横移和下降，根据当前位姿验收，再由 π0.5 读取原始任务指令。检测与选点请求记录 token 和墙钟耗时，实际执行动作计入评测步数。

```bash
PYTHONPATH=experiments:src python -m pytest tests/test_reanchor*.py
```
