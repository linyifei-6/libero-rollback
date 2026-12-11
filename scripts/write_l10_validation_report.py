"""Create the dated L10 image-and-text validation report on the SSH workspace."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


ROOT = Path("runs/2026-12-11-l10-trained")
REPORT = Path("reports/2026-12-11-l10-model-validation.md")
FIGURE = REPORT.with_suffix(".png")
TASKS = ("000", "033", "078", "133", "137", "145", "158", "193", "237", "276")


def load(path):
    return json.loads(path.read_text())


def event_scores(path):
    return {row["case"].split("-t")[1][:3]: row for row in load(path)}


def state(row):
    if row is None or not row["eligible"]:
        return "no injection"
    if not row["full_coverage"]:
        return "unsupported"
    return "exact" if row["all_samples_correct"] else "wrong"


def plot(baseline, trained):
    colors = {"exact": "#278a63", "wrong": "#e7a63b",
              "unsupported": "#b7bec2", "no injection": "#f0f1ef"}
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    for i, task in enumerate(TASKS):
        for j, scores in enumerate((baseline, trained)):
            ax.add_patch(plt.Rectangle((j, i), .94, .88,
                                       facecolor=colors[state(scores.get(task))],
                                       edgecolor="#ffffff", linewidth=2))
    ax.set_xlim(0, 2)
    ax.set_ylim(len(TASKS), 0)
    ax.set_xticks([.47, 1.47], ["Frozen", "L10 trained"])
    ax.set_yticks([i + .44 for i in range(len(TASKS))], [f"t{task}" for task in TASKS])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.legend(handles=[Patch(facecolor=colors[key], label=key) for key in colors],
              loc="lower center", bbox_to_anchor=(.5, 1.0), ncol=4, frameon=False)
    ax.set_title("Held-out row 44: all goal atoms correct around injection", pad=28)
    fig.tight_layout()
    fig.savefig(FIGURE, dpi=180)
    plt.close(fig)


def online(task):
    root = (Path("runs/2026-12-11-l10-online-touch") if task == "000"
            else Path("runs/2026-12-11-l10-online"))
    summaries = list(root.glob(f"l10/b-l10-t{task}-*/seed-4047/summary.json"))
    if not summaries:
        return None
    path = summaries[0]
    info = load(path)
    events = [json.loads(line) for line in (path.parent / "reanchor.jsonl").open()]
    alarms = [item for item in events if item.get("event") == "suspected_rollback"]
    selected = [item for item in events if item.get("event") == "selected"]
    routes = [item for item in events if item.get("event") == "route"]
    verified = [item for item in events if item.get("event") == "anchor_verified"]
    injection = info.get("injection_step")
    alarm = alarms[0] if alarms else None
    expected = {" ".join(info["goal_atoms"][i]) for i in info.get("revoked_goal_indices", [])}
    actual = set(alarm.get("losses", [])) if alarm else set()
    offset = alarm["step"] - injection if alarm and injection is not None else None
    return dict(injection=injection, alarm=offset,
                alarm_step=alarm["step"] if alarm else None,
                losses_match=bool(alarm) and actual == expected,
                selected=(selected[0]["candidate"] if selected else
                          "Start" if routes and routes[0]["target"] == 0 else None),
                anchor_verified=bool(verified), recovered=info.get("recovered", False),
                termination=info.get("termination"))


def main():
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    old = event_scores(ROOT / "baseline-row44-events.json")
    new = event_scores(ROOT / "test-row44-events.json")
    plot(old, new)
    metrics = load(ROOT / "heldout-trained/heldout_results.json")
    base_metrics = load(ROOT / "heldout-baseline/heldout_results.json")
    baseline_by_atom = {tuple(item["atom"]): item for item in base_metrics}
    valid = [new[t] for t in TASKS if new[t]["eligible"]]
    valid_old = [old[t] for t in TASKS if old[t]["eligible"]]
    online_rows = {task: online(task) for task in TASKS}
    live = [item for item in online_rows.values() if item is not None]
    lines = [
        "# 2026-12-11 LIBERO-10 端侧关系模型与在线恢复快验",
        "",
        "π0.5；L0 目标关系。row 40–42 训练，row 43 调阈值，row 44 留出；",
        "在线复测使用 row 47 / seed 4047。相机模型仅使用 agentview RGB 作关系推理，",
        "接触锚点另使用双视角 RGB 与机械臂本体状态。仿真真值只用于标签、注入和离线评分。",
        "",
        f"![十任务留出窗口结果]({FIGURE.name})",
        "",
        "## 留出布局结果",
        "",
        f"row 44 有效注入 {len(valid)}/10；完整目标覆盖从 "
        f"{sum(x['full_coverage'] for x in valid_old)}/{len(valid_old)} 提升到 "
        f"{sum(x['full_coverage'] for x in valid)}/{len(valid)}；注入前后各 15 步、每 5 步抽样，"
        f"所有目标逐帧与同期真值一致从 {sum(x['all_samples_correct'] for x in valid_old)}/{len(valid_old)} "
        f"提升到 {sum(x['all_samples_correct'] for x in valid)}/{len(valid)}。"
        "这是严格窗口指标，不等于在线报警率或独立事件总体准确率。",
        "",
        "| 任务 | 冻结模型 | L10 训练后 | 留出注入步 |",
        "|---|---|---|---:|",
    ]
    for task in TASKS:
        lines.append(f"| t{task} | {state(old.get(task))} | {state(new.get(task))} | "
                     f"{new[task].get('injection') or '无'} |")
    lines += ["", "## 逐关系留出集", "",
              "平衡准确率为真、假召回率的平均；同一回合内相邻帧高度相关，不能当独立回合计数。",
              "", "| 关系 | 冻结 | 训练后 | 正/总帧 |", "|---|---:|---:|---:|"]
    for item in metrics:
        atom = tuple(item["atom"])
        old_score = baseline_by_atom[atom].get("score")
        score = item.get("score")
        def fmt(value):
            if not value or value["balanced_accuracy"] is None:
                return "未覆盖/单类"
            return f"{value['balanced_accuracy']:.1%}"
        count = f"{score['positive']}/{score['n']}" if score else "无"
        lines.append(f"| {' '.join(atom)} | {fmt(old_score)} | {fmt(score)} | {count} |")
    lines += ["", "## row 47 在线结果", "",
              "报警偏移以注入步为零，负值为提前报警；全失效匹配仅比较注入实际撤销的目标原子。",
              "", "| 任务 | 注入 | 首报偏移 | 失效集合匹配 | 选中锚点 | 到位 | 最终恢复 |",
              "|---|---:|---:|---|---|---|---|"]
    for task, item in online_rows.items():
        if item is None:
            lines.append(f"| t{task} | 未完成 | — | — | — | — | — |")
            continue
        alarm_label = (str(item["alarm"]) if item["alarm"] is not None else
                       f"注入前@{item['alarm_step']}" if item["alarm_step"] is not None else "无")
        match_label = ("不适用" if item["injection"] is None else
                       "是" if item["losses_match"] else "否")
        lines.append(f"| t{task} | {item['injection'] if item['injection'] is not None else '无'} | "
                     f"{alarm_label} | {match_label} | {item['selected'] or '无'} | "
                     f"{'是' if item['anchor_verified'] else '否'} | {'是' if item['recovered'] else '否'} |")
    timely = [item for item in live if item["injection"] is not None and item["alarm"] is not None
              and 0 <= item["alarm"] <= 10 and item["losses_match"]]
    injections = [item for item in live if item["injection"] is not None]
    lines += ["", f"在线有效注入 {len(injections)}/{len(live)}；注入后 10 步内完整报警 "
              f"{len(timely)}/{len(injections)}；最终恢复 "
              f"{sum(item['recovered'] for item in injections)}/{len(injections)}。",
              "", "## 结论与限制", "",
              "1. 15 个目标原子现在都有模型输出，但 row 44 的严格窗口全对为 "
              f"{sum(x['all_samples_correct'] for x in valid)}/{len(valid)}，尚未达到 80%。"
              "主要错误是 t078 关门保持期漏判、t137 注入后奶酪误判仍在篮内、t158 奶酪保持期误判。",
              "2. t133、t276 在 row 44 未形成有效延迟注入；第二把摩卡壶在该留出布局只有负帧，"
              "其正类泛化尚未获得独立验证。书本在未注入回合的短暂真帧进入分类训练，但未计回滚检测成功。",
              "3. row 47 的 t137 与 t276 分别于第 385、140 步报警并进入路由，本轮均无有效注入；"
              "日志尚不能单独证明未注入的唯一原因。t033 于注入前 36 步误报；"
              "单纯增加目标全真后的监控门槛未消除保持期误报。",
              "4. t000 的局部接触前锚点在独立在线回合中被选中、路由到位并最终恢复；"
              "Start 对照未恢复，但两次注入分别在 469 与 373 步，故不能把差异归因于选点。"
              "现有仿真状态回放未恢复控制器的观测与接触历史，需要同一动作前缀的配对回放。",
              "5. 当前锚点接触头只覆盖炉灶旋钮和第一把摩卡壶；其他任务仍走 Start。"
              "本轮未建立十任务仿真真值锚点恢复率对照。",
              "", "原始数据：`runs/2026-12-11-l10-coverage/`；模型及留出评分："
              "`runs/2026-12-11-l10-trained/`；在线结果：`runs/2026-12-11-l10-online/`、"
              "`runs/2026-12-11-l10-online-touch/`、`runs/2026-12-11-l10-online-start/`。",
    ]
    REPORT.write_text("\n".join(lines) + "\n")
    print(REPORT)


if __name__ == "__main__":
    main()
