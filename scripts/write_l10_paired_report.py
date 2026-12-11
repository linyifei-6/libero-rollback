"""Summarize same-prefix L10 anchor comparisons with injection-hash checks."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


REPORT = Path("reports/2026-12-11-l10-paired-anchors.md")
FIGURE = REPORT.with_suffix(".png")
MODES = ("start", "touch", "oracle")


def load_result(mode, row, task):
    target = "g" if task == "276" else "both"
    base = Path(f"runs/2026-12-11-l10-paired-{mode}/{row}/l10/"
                f"b-l10-t{task}-{target}-l0/seed-{4000 + row}")
    if row == 40 and task == "000" and mode in ("start", "touch"):
        base = Path(f"runs/2026-12-11-l10-paired-{mode}/l10/"
                    "b-l10-t000-both-l0/seed-4040")
    if row == 44 and task == "000" and mode == "oracle":
        base = Path("runs/2026-12-11-l10-paired-oracle-v2/44/l10/"
                    "b-l10-t000-both-l0/seed-4044")
    path = base / "paired-verification.json"
    if not path.exists():
        return None
    item = json.loads(path.read_text())
    events = [json.loads(line) for line in (base / "reanchor.jsonl").open()]
    selected = next((event for event in events if event.get("event") == "selected"), None)
    verified = [event["target"] for event in events if event.get("event") == "anchor_verified"]
    alarm = next((event for event in events if event.get("event") == "suspected_rollback"), None)
    item.update(selected=selected, verified=verified,
                alarm_step=alarm["step"] if alarm else None)
    return item


def plot(results):
    colors = {True: "#23865e", False: "#da9b47", None: "#c5c9c8"}
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    for index, row in enumerate(range(40, 45)):
        for column, mode in enumerate(MODES):
            item = results[(row, "000", mode)]
            ax.add_patch(plt.Rectangle((column, index), .94, .88,
                                       facecolor=colors[item["recovered"] if item else None],
                                       edgecolor="white", linewidth=2))
    ax.set_xlim(0, 3)
    ax.set_ylim(5, 0)
    ax.set_xticks([.47, 1.47, 2.47], ["Start", "Observed touch", "Contact truth"])
    ax.set_yticks([i + .44 for i in range(5)], [f"row {row}" for row in range(40, 45)])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.legend(handles=[Patch(facecolor=colors[value], label=label)
                       for value, label in ((True, "recovered"), (False, "failed"),
                                            (None, "not run"))],
              loc="lower center", bbox_to_anchor=(.5, 1.0), ncol=3, frameon=False)
    ax.set_title("Same injected state: t000 recovery", pad=26)
    fig.tight_layout()
    fig.savefig(FIGURE, dpi=180)
    plt.close(fig)


def main():
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    results = {(row, "000", mode): load_result(mode, row, "000")
               for row in range(40, 45) for mode in MODES}
    plot(results)
    controls = {(task, mode): load_result(mode, 40, task)
                for task in ("033", "078", "133", "193", "237")
                for mode in ("start", "gripper")}
    all_runs = [item for item in [*results.values(), *controls.values()] if item]
    if not all(item["injection_step_match"] and item["injection_state_match"] for item in all_runs):
        raise RuntimeError("paired report requires matching injection steps and state hashes")
    lines = [
        "# 2026-12-11 L10 同前缀锚点配对验证", "",
        "所有分支逐步重放源回合记录的相同动作，让观测控制器积累历史；注入后才交由各自策略控制。",
        f"本报告 {len(all_runs)} 个分支均通过注入步与注入后仿真状态 SHA-256 一致性校验。",
        "关系预测和观测接触锚点不读取仿真真值；oracle 分支仅用真值接触标签选历史位姿作对照。",
        "", f"![t000 同源注入恢复结果]({FIGURE.name})", "",
        "## t000 五布局", "",
        "| 布局 | Start | 观测接触锚点 | 真值接触锚点 | 观测选点 / 到位 |",
        "|---:|---|---|---|---|",
    ]
    for row in range(40, 45):
        vals = [results[(row, "000", mode)] for mode in MODES]
        selected = vals[1]["selected"] if vals[1] else None
        selected_text = (selected["candidate"] if selected else "无")
        verified = vals[1]["verified"] if vals[1] else []
        lines.append(f"| {row} | " + " | ".join(
            "恢复" if val and val["recovered"] else "未恢复" if val else "未运行"
            for val in vals) + f" | {selected_text} / {verified or '无'} |")
    counts = {mode: sum(bool(results[(row, "000", mode)] and
                             results[(row, "000", mode)]["recovered"]) for row in range(40, 45))
              for mode in MODES}
    lines += ["", f"Start {counts['start']}/5；观测接触锚点 {counts['touch']}/5；"
              f"真值接触锚点 {counts['oracle']}/5。row 44 的观测与真值接触点都物理到位，"
              "但交接后未恢复；Start 恢复。真值接触点不是恢复率上界，"
              "此处不能把‘接触前’等同于‘最佳恢复点’。", "",
              "## 其他摆放任务", "",
              "row 40 的相同注入现场比较 Start 与通用夹爪闭合锚点。",
              "", "| 任务 | Start | 夹爪锚点 | 选点 / 到位 |", "|---|---|---|---|",
    ]
    for task in ("033", "078", "133", "193", "237"):
        start = controls[(task, "start")]
        local = controls[(task, "gripper")]
        selected = local["selected"] if local else None
        lines.append(f"| t{task} | {'恢复' if start and start['recovered'] else '未恢复'} | "
                     f"{'恢复' if local and local['recovered'] else '未恢复'} | "
                     f"{selected['candidate'] if selected else '无'} / "
                     f"{local['verified'] if local else '无'} |")
    lines += ["", "t133 的夹爪锚点选中第 309 步并到位，交接后未恢复；同源 Start 恢复。",
              "t033 没有触发局部选点；该回合的恢复不能计作夹爪锚点成功。",
              "通用规则对这五项没有证明净增益。", "",
              "## 限制与后续", "",
              "1. 当前只覆盖 t000 五布局和其他五任务各一个布局，尚不足以估计十任务恢复率或与完整仿真真值框架比较。",
              "2. 注入状态虽相同，历史控制器内部在同源前缀中运行各自的观测模型；应保存完整控制器事件与采样状态，核对报警时刻和目标集合。",
              "3. 局部点应联合评估物理可达性、场景占用和交接后的策略完成率；候选接触时间只能提供候选，不应单独决定最终锚点。",
              "4. 在未用于训练的 row 48–49，关系窗口仍为 13/17 (76.5%)，低于 80%；检测和锚点两项都尚未达成总目标。",
              "", "原始数据：`runs/2026-12-11-l10-paired-start/`、"
              "`runs/2026-12-11-l10-paired-touch/`、`runs/2026-12-11-l10-paired-oracle/`、"
              "`runs/2026-12-11-l10-paired-oracle-v2/`、`runs/2026-12-11-l10-paired-gripper/`。",
    ]
    REPORT.write_text("\n".join(lines) + "\n")
    print(REPORT)


if __name__ == "__main__":
    main()
