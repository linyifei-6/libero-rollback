"""Summarize independent L10 perception and gripper-anchor follow-up runs."""

import json
from pathlib import Path

import matplotlib.pyplot as plt


ROOT = Path("runs/2026-12-11-l10-independent-full")
REPORT = Path("reports/2026-12-11-l10-independent-followup.md")
FIGURE = REPORT.with_suffix(".png")


def load(path):
    return json.loads(path.read_text())


def score(path):
    data = load(path)
    return {(item["row"], item["case"].split("-t")[1][:3]): item for item in data}


def anchor_run(task):
    root = Path("runs/2026-12-11-l10-gripper-anchor/l10")
    paths = list(root.glob(f"b-l10-t{task}-*/seed-4047/summary.json"))
    if not paths:
        return None
    info = load(paths[0])
    events = [json.loads(line) for line in (paths[0].parent / "reanchor.jsonl").open()]
    selected = next((e for e in events if e.get("event") == "selected"), None)
    verified = [e["target"] for e in events if e.get("event") == "anchor_verified"]
    fallback = [e.get("reason") for e in events if e.get("event") == "fallback"]
    alarm = next((e for e in events if e.get("event") == "suspected_rollback"), None)
    injection = info.get("injection_step")
    return dict(injection=injection, alarm=alarm["step"] if alarm else None,
                selected=selected.get("candidate") if selected else None,
                verified=verified, fallback=fallback, recovered=bool(info.get("recovered")))


def plot(old, new):
    colors = {"pass": "#24845a", "fail": "#e1a64a", "no injection": "#c5c9c8"}
    fig, ax = plt.subplots(figsize=(8, 5.2))
    tasks = ("000", "033", "078", "133", "137", "145", "158", "193", "237", "276")
    for row_index, row in enumerate((48, 49)):
        for task_index, task in enumerate(tasks):
            y = row_index * len(tasks) + task_index
            for column, source in enumerate((old, new)):
                item = source.get((row, task))
                state = ("no injection" if not item or not item["eligible"] else
                         "pass" if item["all_samples_correct"] else "fail")
                ax.add_patch(plt.Rectangle((column, y), .94, .88,
                                           facecolor=colors[state], edgecolor="white", linewidth=2))
    ax.set_xlim(0, 2)
    ax.set_ylim(20, 0)
    ax.set_xticks([.47, 1.47], ["Original", "Refined"])
    ax.set_yticks([i + .44 for i in range(20)],
                  [f"row {row} / t{task}" for row in (48, 49) for task in tasks])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("Independent L10 injection windows")
    fig.tight_layout()
    fig.savefig(FIGURE, dpi=180)
    plt.close(fig)


def main():
    old = score(ROOT / "original-events.json")
    new = score(ROOT / "refined-events.json")
    plot(old, new)
    valid = [item for item in new.values() if item["eligible"]]
    old_valid = [item for item in old.values() if item["eligible"]]
    anchors = {task: anchor_run(task) for task in ("033", "133", "145", "193", "237", "276")}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 2026-12-11 L10 独立布局与夹爪锚点复验", "",
        "π0.5；关系训练使用 row 40–43、45，开发检查使用 row 43、46。",
        "row 44 曾用于定位错误，不能作为最终独立测试；row 48、49 从未进入本轮训练或调阈值。",
        "原模型为 `runs/2026-12-11-l10-trained/camera_atoms.pt`；改进模型为",
        "`runs/2026-12-11-l10-hardcase-paired/camera_atoms.pt`。", "",
        f"![独立布局关系结果]({FIGURE.name})", "",
        "## 关系检测", "",
        f"row 48–49 共 {len(valid)} 次有效注入。注入前后各 15 步、每 5 步取一次，",
        f"所有目标与同期真值逐帧一致：原模型 {sum(x['all_samples_correct'] for x in old_valid)}/{len(old_valid)}，",
        f"改进模型 {sum(x['all_samples_correct'] for x in valid)}/{len(valid)} "
        f"({sum(x['all_samples_correct'] for x in valid) / len(valid):.1%})。目标 80% 尚未达到。",
        "该指标比单次关系判断或在线双帧报警严格；相邻帧属于同一事件。", "",
        "| 布局 | 任务 | 原模型 | 改进模型 | 注入步 |", "|---:|---|---|---|---:|",
    ]
    for key, item in sorted(new.items()):
        row, task = key
        baseline = old[key]
        def status(value):
            if not value["eligible"]:
                return "无有效注入"
            return "全对" if value["all_samples_correct"] else "有误判"
        lines.append(f"| {row} | t{task} | {status(baseline)} | {status(item)} | "
                     f"{item.get('injection') or '无'} |")
    lines += ["", "改进模型仍失败的四个事件：", ""]
    for key, item in sorted(new.items()):
        if not item["eligible"] or item["all_samples_correct"]:
            continue
        errors = []
        for atom, evidence in item["atoms"].items():
            wrong = [f"{r['step']}({int(r['truth'])}->{int(r['predicted'])})"
                     for r in evidence["pre"] + evidence["post"]
                     if r["predicted"] is not None and r["predicted"] != r["truth"]]
            if wrong:
                errors.append(f"`{atom}`: {', '.join(wrong)}")
        lines.append(f"- row {key[0]} t{key[1]}: {'; '.join(errors)}")
    lines += ["", "额外的困难任务 row 45–46：原模型 1/6，第一次高分辨率改进版 3/6。",
              "row 45 用于第二轮训练、row 46 用于开发检查，均不计入上述独立分母。",
              "row 47 的 t137、t158 第二轮在线运行均在注入后 8 步完整报警并恢复。",
              "这两例与旧运行不是严格配对轨迹。", "",
              "## 夹爪闭合锚点", "",
              "在 row 40–44 的离线审计中，80 个 On/In 原子回合有 41 个真值抓取起点；",
              "其中 38 个的‘首次关系成立前最后一次夹爪闭合’落在目标抓取起点前 25 步至后 5 步。",
              "缺少抓取起点或错配的回合不能用该规则证明对象归属。",
              "row 47 在线运行使用观测闭合事件和保存的本体位姿选闭合前 5 步；仿真真值未输入选点器。",
              "", "| 任务 | 注入 | 首报 | 选点 | 到位点 | 回退原因 | 最终恢复 |",
              "|---|---:|---:|---|---|---|---|",
    ]
    for task, item in anchors.items():
        if item is None:
            continue
        lines.append(f"| t{task} | {item['injection'] or '无'} | {item['alarm'] or '无'} | "
                     f"{item['selected'] or '无'} | {item['verified'] or '无'} | "
                     f"{item['fallback'] or '无'} | {'是' if item['recovered'] else '否'} |")
    lines += ["", "六次中 t033、t133、t193 的局部路由因超时回退 Start；"
              "t145、t237、t276 的局部点到位。t133 最终恢复，t276 无有效注入。",
              "该组与原 Start 运行的注入时刻不完全一致，不能据此确认通用锚点增益或达到仿真真值恢复率。",
              "", "## 下一步", "",
              "1. 关系侧补 t000 壶在炉上、t237 布丁在盘右侧、t276 书本出格和 t078 杯入微波炉的独立布局困难样本；保持按回合/布局隔离训练与评估。",
              "2. 为锚点建立相同动作前缀的配对回放，且恢复观测历史、夹爪事件和基策略状态；对 Start、观测锚点、仿真真值锚点比较同一注入现场的成功率。",
              "3. 对局部路由超时记录各阶段末端位置与夹爪占用，避免把不可达点或持物状态误归为选点失败。",
              "", "原始结果：`runs/2026-12-11-l10-independent-full/`、"
              "`runs/2026-12-11-l10-independent/`、`runs/2026-12-11-l10-gripper-anchor/`；"
              "锚点审计：`runs/2026-12-11-l10-anchors/grasp-audit.csv`。",
    ]
    REPORT.write_text("\n".join(lines) + "\n")
    print(REPORT)


if __name__ == "__main__":
    main()
