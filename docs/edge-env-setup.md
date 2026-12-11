# 端侧感知环境：宿主机代理联网与重建（2026-12-09）

对应 [`reanchor-edge-model-plan.md`](reanchor-edge-model-plan.md) 工作包 1–2 与
[`edge-perception-report-20261209.md`](edge-perception-report-20261209.md) 第 1 节。
原报告记录的是"服务器无外网、离线搬运依赖"的临时方案；本文记录随后确认的宿主机代理
联网方式，以及在此基础上重建的正式环境。

## 1. 网络现状

服务器（`ubuntu@192.168.9.115`，`NF5468A5`，Ubuntu 22.04）本身**没有默认路由**：

```text
$ ip route
192.168.9.0/24 dev ens5f1 proto kernel scope link src 192.168.9.115
```

因此直连 pypi / GitHub 会失败，本地 `systemd-resolved`（127.0.0.53）也没有上游 DNS。
出网必须走宿主机代理：

| 项 | 值 |
|---|---|
| 代理地址 | `http://192.168.9.114:7890`（HTTP 与 SOCKS5 均可，常见的混合代理端口） |
| 与服务器时延 | 0.1 ms（同交换机/宿主机网络） |
| 出口 IP | `66.90.98.106` |
| 旧文档地址 | `192.168.9.103:7890`，当前 ARP `INCOMPLETE`、不可达 |

`~/.bashrc` 里原本定义了 `setproxy`，但指向已下线的 `.103`，且 URL 末尾多一个空格，
所以之前的会话会误判为"无外网"。

## 2. 已做的配置

### 2.1 shell：`setproxy` 自动挑选可用代理

`~/.bashrc` 改为按候选列表探测（先 `.114`，再旧地址 `.103`），只有真正能取到
`https://pypi.org/simple/six/` 时才导出变量：

```bash
HOST_PROXY_CANDIDATES=("http://192.168.9.114:7890" "http://192.168.9.103:7890")
setproxy     # 自动选择可达代理，设置 http_proxy/https_proxy/no_proxy（含大写）
unsetproxy   # 清除
```

交互式终端执行 `setproxy` 即可；执行 `sudo` 时按原提示加 `-E` 保留代理变量。

### 2.2 pip / git：无需每次 export

| 文件/配置 | 内容 |
|---|---|
| `~/.config/pip/pip.conf` | `proxy = http://192.168.9.114:7890`；索引保留清华 tuna |
| `git config --global http.proxy` / `https.proxy` | `http://192.168.9.114:7890` |

pip 实测即使不设置环境变量也能下载（`pip download six` 成功）。索引速度（同一代理下、
下载 ultralytics wheel）：`aliyun 3.5s` < `tuna 6.7s` ≈ `ustc 7.3s` < `pypi 31s`，
需要大包时可临时 `-i https://mirrors.aliyun.com/pypi/simple`。

### 2.3 Python 环境：venv + 复用 xzy/env

```text
~/whj/venvs/edge-percept    venv（--system-site-packages，base = /home/ubuntu/xzy/env）
```

用 `--system-site-packages` 从 `xzy/env` 创建，`torch 2.6.0+cu124`、`torchvision 0.21.0`、
`cv2 5.0.0`、`numpy 2.2.6` 直接可见、不重复安装；venv 内只装缺失项：

```bash
~/whj/venvs/edge-percept/bin/python -m pip install --no-deps \
  ultralytics==8.4.231 polars==2.0.0 ultralytics-thop==2.2.5 nvidia-ml-py==13.615.71
# polars 2.x 的引擎在单独的 polars-runtime-32 轮子（约 52 MB）里，
# 见 setup_env.sh：用可续传 curl 从 PyPI 下载并校验 sha256 后本地安装。
```

`--no-deps` 是为了不把 torch/torchvision 再装一遍、也不让 pip 用 `opencv-python`
覆盖 `xzy/env` 的 `opencv-python-headless 5.0.0`；缺失的包已单独固定版本安装。
`polars` 2.x 拆成 meta 包，必须额外装同版本 `polars-runtime-32`，否则 import 报警
`Polars binary is missing`。该轮子用 pip 直连时曾在中途停滞（代理对大文件限速/断流），
因此 `setup_env.sh` 改为 `curl -C -` 续传，并核对 PyPI 公布的
sha256 `0d6ac584…3f911` 后再安装。

### 2.4 权重：联网下载并校验

```bash
curl -L -o ~/whj/edge-dist/yolo11n-seg.pt \
  https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n-seg.pt
# 6,182,636 B
# sha256 55ed65c56c91713d23e8402371c6c49a6fd84f257f7dce452e8d70e41dcbe152
```

与报告里离线搬运的文件逐字节一致，说明联网路径可用、且供应链可复核。

### 2.5 启动器 `experiments/edge_perception/run.sh`

默认使用 `~/whj/venvs/edge-percept/bin/python`，并设
`CUDA_DEVICE_ORDER=PCI_BUS_ID`，使 `--device 0` 对应 V100（与报告口径一致）；
venv 缺失时回退到旧的 `xzy/env + ~/whj/edge-deps` 布局。

## 3. 验证

| 检查 | 结果 |
|---|---|
| `import torch` | `2.6.0+cu124`，`cuda.is_available() == True` |
| `import ultralytics/polars/pynvml/thop` | OK（polars runtime 正常） |
| 冒烟测试（1 视频 × 12 帧） | **8/8 PASS**，9 框（bottle 6 / frisbee 2 / clock 1），覆盖率 66.7%，耗时 ≈3 s |
| 权重 sha256 | 与报告一致 |
| `setup_env.sh` 全量重建 | 通过：删掉 venv 重建后 import 与冒烟测试仍为 8/8 |

冒烟产物：`runs/edge-smoke-online/`（`smoke-summary.json`、`smoke/*.jsonl`、`smoke/frames/*.png`）。

## 4. 一键重建

```bash
bash experiments/edge_perception/setup_env.sh
```

脚本会设置代理、重建 venv、安装固定版本依赖、下载并校验权重；可重复执行。

## 5. RTMDet-Ins-tiny 正式接入（2026-12-09）

计划的首选基线是 RTMDet-Ins-tiny。服务器联网后，最终采用**源码编译 mmcv**的方式
正式接入，不再使用探针 shim。

### 5.1 环境

```text
~/whj/venvs/edge-mmdet        venv（--system-site-packages，与 edge-percept 隔离）
mmengine 0.10.7 + mmdet 3.3.0 + mmcv 2.1.0（源码编译，含 _ext）
torch 2.6.0+cu124（复用 xzy/env）
~/whj/edge-dist/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco.pth
  （22,757,492 B，sha256 ec670f7e…11885，与官方文件名一致）
```

编译命令（CUDA 12.4、sm_70/80/90，约 10 分钟）：

```bash
CUDA_HOME=/usr/local/cuda-12.4 TORCH_CUDA_ARCH_LIST="7.0;8.0;9.0" MAX_JOBS=16 \
  ~/whj/venvs/edge-mmdet/bin/python -m pip install --no-build-isolation "mmcv==2.1.0"
```

验证：`import mmcv._ext`、`from mmdet.apis import init_detector` 均通过；
`mmcv 2.1.0 < 2.2.0` 满足 mmdet 3.3.0 的版本约束。

### 5.2 代码接入

- `edge_perception/detector.py` 新增 `RTMDetSegmenter`，与 YOLO 共用
  `predict(frame) -> list[Detection]` 接口（框、类别、置信度、掩膜面积/质心）。
- CLI 增加 `--backend {yolo,rtmdet}` 与 `--rtmdet-config`；`run.sh` 检测到
  `--backend rtmdet` 时自动切换到 `edge-mmdet` 解释器。
- 批处理报告记录实际后端与模型名。

### 5.3 验证结果

- 冒烟：4 帧、16 框、p50 53.9 ms，**8/8 PASS**。
- 同口径批量（32 视频 × 40 帧 = 1280 帧，V100，FP32，conf=0.25）：

| 指标 | YOLO11n-seg | RTMDet-Ins-tiny（正式） |
|---|---:|---:|
| 检测框 | 1412 | 5482 |
| det/frame | 1.10 | 4.28 |
| 有检测帧占比 | 85.0% | 99.0% |
| 检测 p50 | 26.05 ms | 34.78 ms |
| 检测 p95 | 37.92 ms | 40.27 ms |
| 端到端单帧 p50 | 30.69 ms | 39.11 ms |
| 峰值 RSS | 1961 MB | 1970 MB |

与之前的 shim 探针（5487 框、28.6 ms）几乎一致，说明正式编译的 mmcv 行为正确。
RTMDet 框更多、更偏场景级（桌子/椅子），类别仍是 COCO 语义：

`bottle 1285 / cup 684 / book 653 / dining table 467 / clock 463 / laptop 262 /
cell phone 221 / toilet 153 / remote 151 / chair 143`。

### 5.4 历史探针

`experiments/edge_perception/rtmdet_probe.py`（torchvision NMS shim）保留为历史记录，
正式后端已取代它；`reports/RTMDET-FORMAL-20261209.md` 记录本次接入。

## 6. 限制与注意

- **apt/docker 等系统级操作**没有免密 sudo，仍需 `sudo -E apt-get ...`（`-E` 保留代理）；
  本次环境全部在用户目录内完成，未改系统包。
- **直连 DNS 与 `ping` 仍不可用**：域名解析由代理完成；需要直连的命令会失败，属预期。
- 代理依赖宿主机 `192.168.9.114`。若宿主机换地址，需同步修改 `.bashrc` 的
  `HOST_PROXY_CANDIDATES`、`pip.conf` 与 git 代理配置；`.114` 不可达时会自动回退到
  旧地址 `.103`（当前仍离线）。
- 机器为多用户共享 GPU（V100/H100/A800），`--device 0` 是 V100；跑批前先看
  `nvidia-smi` 显存与占用。
- 本机 CPU 资源也共享，避免在这里跑高 CPU 占用的编译/预处理任务。
