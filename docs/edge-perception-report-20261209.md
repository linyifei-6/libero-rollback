# 端侧感知基线：视频测试与冒烟测试（2026-12-09）

> **备份说明**：本报告记录 GPU 服务器（`poilzero-h100`，`ubuntu@192.168.9.115`）上的运行结果；
> 感知代码位于服务器仓库 `libero-rollback/experiments/edge_perception/`，本仓库备份计划与报告两份文档。
> 服务器无外网，依赖与权重的离线搬运方式见报告第 1 节。

对应 [`docs/reanchor-edge-model-plan.md`](../docs/reanchor-edge-model-plan.md) 工作包 1–2：
把"缓存的录像 → 结构化端侧状态"这条链路在 GPU 服务器上跑通，并给出可复现的数字基线。
**不含**关系真值判定、锚点排序与恢复控制。

## 0. 结论先说

1. 冒烟测试 8/8 通过（12 帧、9 个检测、检测 p50 27.5 ms），链路可跑。
2. 视频测试 32 个视频 × 40 帧 = 1280 帧，全部完成、0 失败；检测 p50 26.1 ms、p95 37.9 ms，
   端到端单帧 p50 30.7 ms（含解码 4.1 ms），进程 RSS 峰值 1.96 GB。
3. **先裁掉录像底部状态面板**是必要的：同一批视频，未裁剪时有 11 个 `tv`、6 个 `keyboard`、
   7 个 `traffic light` 检测（都来自文字面板），裁剪后它们消失，有检测帧占比从 65.9% 升到 85.0%。
4. **COCO 权重在本场景语义不可用**：机械臂被判成 `bottle`，收纳篮被判成 `toilet`。
   覆盖率能说明链路通，不能说明感知对——按计划下一阶段必须换 RTMDet-Ins-tiny 并在本视角微调。

## 1. 环境（离线约束下的搭建方式）

服务器**没有外网**（pypi / 清华镜像 / GitHub 全部不可达，`ping` 也失败），且未装
`python3-venv`、无任何检测器权重。实际做法：

| 项 | 方案 |
|---|---|
| torch / torchvision / cv2 | 复用已有的 `/home/ubuntu/xzy/env`（py3.10.22，torch 2.6.0+cu124，torchvision 0.21.0，cv2 5.0.0） |
| ultralytics | 在本地下载 `ultralytics-8.4.231-py3-none-any.whl` 及其缺失依赖（`polars`、`nvidia-ml-py`、`ultralytics-thop`），scp 到服务器，`pip install --no-index --no-deps --target ~/whj/edge-deps` |
| 权重 | 本地下载 `yolo11n-seg.pt`（6,182,636 B，sha256 `55ed65c5…be152`）后 scp |
| 运行 | `experiments/edge_perception/run.sh` 设置 `PYTHONPATH=~/whj/edge-deps:<repo>/experiments` 后调用 `python -m edge_perception` |
| GPU | Tesla V100-PCIE-32GB（`cuda:0`，驱动 580.178.04），其余 6 卡未使用 |

## 2. 冒烟测试

```bash
./run.sh smoke \
  --video runs/b-vlajepa-libero-budget-20261124-1216/goal/shard0-of1/goal/b-goal-t000-c0/seed-0/video.mp4 \
  --out runs/edge-smoke --stride 10 --frames 12 --annotate 3 --device 0
```

| 检查项 | 结果 |
|---|---|
| 视频解码 | PASS 720×900 @ 20 fps |
| 采样帧数 | PASS 12 帧（stride 10） |
| JSONL 行数 == 帧数 | PASS 12/12 |
| 检测延迟 | PASS p50 27.5 ms / p95 38.5 ms |
| 记录字段完整 | PASS 12 行全含 `schema_version/video/case/suite/frame/detections/tracks/relations/timing` |
| 关系谓词 | PASS 8 个任务谓词全为 `unknown` + `target_visible` |
| 有检测 | PASS 9 框（bottle 6 / frisbee 2 / clock 1） |
| 帧覆盖率 | 66.7%（8/12） |

产物：`runs/edge-smoke/smoke-summary.json`、`runs/edge-smoke/smoke/*.jsonl`、`smoke/frames/*.png`。
整段耗时 4.1 s（含模型加载与 2 次预热）。

## 3. 视频测试

```bash
./run.sh batch --run b-vlajepa-libero-budget-20261124-1216 \
  --suites goal object spatial l10 --per-suite 8 \
  --stride 10 --max-frames 40 --annotate 2 --out runs/edge-video-test-20261209 --device 0
```

### 3.1 总体

| 指标 | 值 |
|---|---|
| 视频 / 采样帧 | 32 / 1280 |
| 检测框 | 1412（1.10 / 帧） |
| 有检测帧占比 | **85.0%**（1088/1280） |
| 检测延迟 | p50 26.05 ms，p95 37.92 ms |
| 端到端单帧 | p50 30.69 ms（解码 4.07 + 检测 26.05 + 关联 ~0.05） |
| 峰值内存 | RSS 1961 MB（含 CUDA context）/ 显存 80 MB |
| 轨迹 | 新建 247 条，单帧轨迹占比 0.497 |
| 总耗时 | 49.4 s（约 1.5 s/视频） |

### 3.2 分 suite

| suite | videos | frames | detections | det/frame | coverage | detect p50 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| goal | 8 | 320 | 221 | 0.69 | 62.2% | 25.59 |
| object | 8 | 320 | 509 | 1.59 | 100.0% | 31.78 |
| spatial | 8 | 320 | 387 | 1.21 | 100.0% | 26.32 |
| l10 | 8 | 320 | 295 | 0.92 | 77.8% | 25.50 |

goal 最低（62.2%）：该 suite 的主体是炉灶/碗碟，COCO 里没有对应类别，检测器只能抓到
罐子、书、剪刀等通用物体。

### 3.3 裁剪前后对比（同一批 32 个视频）

| | 未裁剪（720×900） | 裁剪到 agentview（720×513） |
|---|---:|---:|
| 检测框 | 1186 | 1412 |
| det/frame | 0.93 | 1.10 |
| 有检测帧占比 | 65.9% | **85.0%** |
| 检测 p50 | 26.0 ms | 26.1 ms |
| 面板伪类 | `tv` 11、`keyboard` 6、`traffic light` 7 | 全部消失 |

裁剪后检测数反而增加：画面被放大到 640 输入，小物体更容易检出；同时去掉了文字面板的
伪检测。版式测量：6 个视频一致为 720×900，状态面板固定从 y=513 开始（57%），由
`video.panel_top()` 自动检测（自底部向上找第一排非暗行，失败回退 57%）。

## 4. 数据契约（`schema_version = 1`）

一帧一行，关键字段：

| 字段 | 说明 |
|---|---|
| `video / case / suite / frame{index,time_s}` | 来源与时间戳 |
| `image{width,height}` | 感知视图尺寸（裁剪后 720×513） |
| `source{width,height,view,panel_top,crop_xyxy}` | 原始尺寸与裁剪信息，保证可回溯 |
| `detections[]` | `det_id, class_id, class_name, conf, box_xyxy, mask_area_px, mask_centroid_px` |
| `tracks[]` | `track_id, det_id, class_*, conf, box_xyxy, age`（贪心 IoU 关联，等价 ByteTrack 简化版） |
| `relations.predicates` | 8 个任务谓词一律 `unknown`（`rgb_only_no_depth_or_object_pose`）+ `target_visible` |
| `relations.pairs_2d` | 两两中心距、归一化距离、bbox 包含率，带 `caveat: 2d_only` |
| `timing{decode_ms,detect_ms,track_ms,total_ms}` | 逐帧分段时延（检测段含 CUDA 同步） |

产物：`runs/edge-video-test-20261209/{aggregate.json, report.md, <suite>/<case>.jsonl, <suite>/frames/*.png}`。

## 5. 发现与限制

- **语义错配是主要矛盾**：`bottle` 585、`book` 339、`scissors` 203 里混着机械臂、收纳篮、
  抽屉把手；`toilet` 44 实际是收纳篮。覆盖率可以当天花板指标，不能当精度指标。
- **腕部相机内嵌在 agentview 右上角**，当前作为同一视图推理，未拆分；双视图分别推理是
  下一处改动（`source.view` 已预留字段）。
- 轨迹无重识别，遮挡后按新轨迹计（单帧轨迹占比 0.497 偏高）。
- 单帧串行、FP32、无批处理/量化/TensorRT；端侧板卡时延需另测。

## 6. 下一步（按计划工作包 3–4）

1. 用 RTMDet-Ins-tiny 替换 YOLO11n-seg，在同一批视频上复测，做同口径对照。
2. 在 LIBERO 视角上微调检测器（类别：摩卡壶、炉灶、旋钮、白杯、盘、收纳篮、抽屉）。
3. 拆分 agentview / wrist 两路，各自独立记录 `source.view`。
4. 用仿真真值逐帧对齐，算检测召回、ID 切换、关系判定的精确率/召回率/未知率。
5. 到达门槛后再接入 `experiments/reanchor` 的 `observe/propose` 接口，跑闭环。

## 7. 复现

```bash
cd /home/ubuntu/whj/workspace/libero-rollback/experiments/edge_perception
./run.sh list  --run b-vlajepa-libero-budget-20261124-1216
./run.sh smoke --video <video.mp4> --out runs/edge-smoke --device 0
./run.sh batch --run b-vlajepa-libero-budget-20261124-1216 --per-suite 8 \
               --stride 10 --max-frames 40 --out runs/edge-video-test-20261209 --device 0
```

依赖与权重位置：`~/whj/edge-deps`（ultralytics 等）、`~/whj/edge-dist/yolo11n-seg.pt`。
