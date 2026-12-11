# 端侧感知基线（视频测试 / 冒烟测试）

对应 [`docs/reanchor-edge-model-plan.md`](../../docs/reanchor-edge-model-plan.md) 工作包 2：
对缓存录像做离线批量推理，输出结构化 JSONL，供后续与仿真真值逐帧对照。
本目录只做**感知**，不含恢复控制、不含锚点排序。

## 链路

```text
video.mp4 ──(cv2 解码, stride 采样)──> frame
                                        │
                          YOLO11n-seg 实例分割（COCO 权重，仅作初始化）
                                        │
                          detections: class / conf / box / mask 面积与质心
                                        │
                          贪心 IoU 关联（ByteTrack 等价简化版）→ track_id
                                        │
                    关系估计：任务谓词全部 unknown + 2-D 配对几何
                                        │
                        frame.jsonl（一帧一行）+ summary.json + report.md
```

**为什么谓词是 `unknown`**：只有 RGB、没有深度和物体位姿时，计划明确不许承诺
接触、包含或厘米级几何（"无法观测的接触事件输出未知"）。所以
`relations.predicates.{on,in,next_to,above,grasped,touched,open,closed}` 一律
`{"state":"unknown","reason":"rgb_only_no_depth_or_object_pose"}`；唯一能断言的是
`target_visible`（分割器的可见性陈述）。可观测的 2-D 几何单独放在
`relations.pairs_2d`，并带 `caveat: 2d_only`。

## 运行

服务器没有默认路由，出网走宿主机代理（`http://192.168.9.114:7890`，交互式 shell 用
`setproxy` 开启）。环境：`~/whj/venvs/edge-percept`（venv，`--system-site-packages`
复用 `xzy/env` 的 torch/torchvision/cv2，ultralytics 等从 PyPI 安装），权重在
`~/whj/edge-dist/yolo11n-seg.pt`。联网说明、一键重建脚本见
[`docs/edge-env-setup.md`](../../docs/edge-env-setup.md)。

检测后端用 `--backend` 选择：

- `yolo`（默认）：`edge-percept` venv 里的 ultralytics YOLO11n-seg；
- `rtmdet`：`edge-mmdet` venv 里的 MMDetection RTMDet-Ins-tiny（mmdet 3.3 +
  源码编译的 mmcv）；`./run.sh --backend rtmdet ...` 会自动切换到该解释器。

```bash
cd /home/ubuntu/whj/workspace/libero-rollback/experiments/edge_perception

# 列出某个 run 里的视频
./run.sh list --run b-vlajepa-libero-budget-20261124-1216

# 冒烟测试：1 个视频、12 帧、3 张带框 PNG，逐项断言
./run.sh smoke \
  --video /home/ubuntu/whj/workspace/libero-rollback/runs/c-vlajepa-smoke/l10/d-l10-t000-early-l0/seed-0/video.mp4 \
  --out runs/edge-smoke

# 视频测试：每个 suite 抽 8 个视频 × 40 帧
./run.sh batch --run b-vlajepa-libero-budget-20261124-1216 \
  --per-suite 8 --stride 10 --max-frames 40 \
  --out runs/edge-video-test
```

退出码：`0` 通过、`1` 断言失败或有视频处理失败、`2` 环境/参数错误。

## 产物

```text
<out>/
├── <suite>/<case>.jsonl     # 一帧一行
├── <suite>/frames/*.png     # 带框 + track_id 的抽样帧（--annotate N）
├── smoke-summary.json       # smoke 专用
├── aggregate.json           # batch 聚合（含逐视频 summary）
└── report.md                # batch 的 Markdown 结果表
```

单帧记录（`schema_version = 1`）：

| 字段 | 含义 |
|---|---|
| `video / case / suite` | 来源标识 |
| `frame.index / time_s` | 原始帧号与时间戳 |
| `image.width / height` | 解码尺寸 |
| `detections[]` | `det_id, class_id, class_name, conf, box_xyxy, mask_area_px, mask_centroid_px` |
| `tracks[]` | `track_id, det_id, class_*, conf, box_xyxy, age` |
| `relations.predicates` | 任务谓词（`unknown`）+ `target_visible` |
| `relations.pairs_2d` | 两两中心距、归一化距离、bbox 包含率 |
| `timing` | `decode_ms / detect_ms / track_ms / total_ms`（检测段含 CUDA 同步） |

## 已知限制

- COCO 预训练权重未在 LIBERO 视角上微调：类别名与任务物体不对应，召回只说明
  "链路可用"，不代表感知能力；下一阶段按计划换 RTMDet-Ins-tiny 并在本数据上微调。
- 轨迹为贪心 IoU 关联，无重识别，遮挡后按新轨迹计（`singleton_ratio` 可反映）。
- 目标是 agentview 单路视频；双相机（含腕部）与深度属于后续工作。
- 延迟为单帧串行、FP32、未做批处理/量化/TensorRT。
