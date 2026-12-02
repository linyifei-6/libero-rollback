# 带视频证据的实验报告模板规范（`experiment-report-video-v1.0`）

> 定位：在 `experiment-report-v1.0`（13 节纯数据报告）之上，追加 **§13 视频证据**，
> 让每个 case 的 S/G/A/I 与 C0 录像可以直接在报告里并排播放、按结局筛选。
>
> 组成（三者配套，章节与 token 契约见下）：
> - `experiment-report.html`（基础模板，13 节，**不改动**）
> - `video-appendix.html`（§13 片段）、`video-appendix.css`、`video-appendix.js`
>
> 生成方式：先按基础模板填出 `experiment-report.html`，再由 `scripts/aa_video_report.py`
> 把附录片段注入 `<main>` 末尾、把 CSS 注入 `</head>` 前、把 JS 注入 `</body>` 前，
> 并在左侧导航“证据”分组追加 `13. 视频证据` 链接。

## 1. 章节

| 节 | 内容 | 来源 |
|---|---|---|
| 0–12 | 与 `experiment-report-v1.0` 完全一致（数字、口径、CI 均不变） | `aggregate.json` |
| 13.1 视频总览 | 组别 × 视频数 × 成功数、录制协议、命名规则 | `videos/` + `results/` |
| 13.2 逐例视频卡 | 每例一张卡：锚点帧、变化对象、S/G/A/I + C0 播放器、步数与结局 | `decisions/` + `results/` |
| 13.3 完整性审计 | 每个 MP4 的存在性 + 解码帧数与结果 JSON 一致 | 审计脚本 |
| 13.4 诊断视频 | 事后 probe 视频（单独归档，不进主结果） | `probe/` |
| 13.5 未录制清单 | 无效源（没有注入/没有路线）及原因 | `decisions/` |

## 2. Token 契约（§13）

| token | 必需 | 说明 |
|---|---|---|
| `VIDEO_SUMMARY_TABLE` | ✅ | 列：`组｜视频数｜成功｜说明`；完整 `<table>` |
| `VIDEO_FILTERS` | ✅ | 筛选按钮组（`data-key` / `data-value`），纯内联 |
| `VIDEO_CARDS` | ✅ | 每例 `<details class="vcase" data-model data-init data-suite data-outcome>`；内部 `<video>` 用相对路径 |
| `VIDEO_AUDIT_TABLE` | ✅ | 列：`范围｜MP4 数｜帧数核对｜说明` |
| `VIDEO_PROBE_TABLE` | ✅ | 列：`case｜锚点帧｜结局｜步数｜视频` |
| `VIDEO_MISSING_TABLE` | ✅ | 列：`case｜run｜原因｜视频`；无效源单列，不显示播放器 |
| `VIDEO_BASE` | ✅ | 视频相对前缀（报告与 `videos/` 同级时为空；在 `docs/` 下时为 `../`） |

## 3. 硬性要求

1. **不引入外部资源**：无 `http(s)://`、无 `<link>`、无 `<script src>`、无外链字体/图片；
   所有 CSS/JS 内联；`file://` 双击可播。
2. **视频路径相对报告文件**：报告必须与 `videos/`、`c0/`、`probe/` 放在同一目录树，
   或通过 `VIDEO_BASE` 正确指过去；生成后必须逐条检查文件存在。
3. **视频与判定一一对应**：卡片上的帧号/步数/结局必须来自同一 case 的 `decisions/` 与 `results/`，
   不得手填；`frames` 字段必须与解码帧数一致。
4. **N/A 仍是 N/A**：没有录像的无效源进 §13.5，不显示播放器、不算失败。
5. **默认按需加载**：`<video preload="metadata">`，不自动播放；页面不得因 500+ 播放器卡死。
6. 报告自检：卡片数 = 有效 case-run 数；每个卡片至少 4 个播放器；筛选按钮无死链；
   `videos/` 引用全部存在。

## 4. 验收清单

- [ ] §13 在导航中可跳转，且位于 §12 之后；
- [ ] 卡片总数 = 有效 case-run 数（本轮 101）；
- [ ] 每卡 S/G/A/I 齐全，C0 同目录存在时显示；
- [ ] 所有 `src` 指向的文件存在（脚本逐条校验，0 缺失）；
- [ ] 筛选“救回 / 丢失 / 双成功 / 双失败 / 模型 / init”工作正常；
- [ ] 完整性审计数字与 `results.csv` 一致；
- [ ] 全文无 `{{` 残留、无主机绝对路径与用户名；
- [ ] HTML 无外部资源，白底，`file://` 可开。

## 5. 已知限制

- 视频为 20 fps 的 512×312 拼接画面（场景 + 腕部），不是原始分辨率；
- 单个 HTML 内嵌 500+ 播放器，首次打开会有一次本地文件列举开销（文件系统快，通常 < 1 s）；
- 模板不负责逐帧标注（那属于 review-report 的职责）。
