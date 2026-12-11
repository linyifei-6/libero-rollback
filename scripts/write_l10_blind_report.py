"""Report new independent L10 relation scores after four-head retraining."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


ROOT = Path("runs/2026-12-11-l10-blind30-31")
REPORT = Path("reports/2026-12-11-l10-blind30-31.md")
FIGURE = REPORT.with_suffix(".png")
TASKS = ("000", "033", "078", "133", "137", "145", "158", "193", "237", "276")


def read(name):
    return {(item["row"], item["case"].split("-t")[1][:3]): item
            for item in json.loads((ROOT / name).read_text())}


def state(item):
    if item is None or not item["eligible"]:
        return "no injection"
    return "correct" if item["all_samples_correct"] else "error"


def plot(base, refined):
    colors = {"correct": "#29865c", "error": "#d9a044", "no injection": "#c5c9c8"}
    fig, ax = plt.subplots(figsize=(7.0, 5.0))
    for i, (row, task) in enumerate((row, task) for row in (30, 31) for task in TASKS):
        for j, data in enumerate((base, refined)):
            ax.add_patch(plt.Rectangle((j, i), .94, .88,
                                       facecolor=colors[state(data.get((row, task)))],
                                       edgecolor="white", linewidth=2))
    ax.set_xlim(0, 2)
    ax.set_ylim(20, 0)
    ax.set_xticks([.47, 1.47], ["Prior model", "Four retrained heads"])
    ax.set_yticks([i + .44 for i in range(20)],
                  [f"row {row} / t{task}" for row in (30, 31) for task in TASKS])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.legend(handles=[Patch(facecolor=color, label=name) for name, color in colors.items()],
              loc="lower center", bbox_to_anchor=(.5, 1), ncol=3, frameon=False)
    ax.set_title("Independent L10 injection windows", pad=26)
    fig.tight_layout()
    fig.savefig(FIGURE, dpi=180)
    plt.close(fig)


def main():
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    base, refined = read("base-events.json"), read("v4-events.json")
    plot(base, refined)
    valid = [item for item in refined.values() if item["eligible"]]
    valid_base = [item for item in base.values() if item["eligible"]]
    if len(base) != 20 or len(refined) != 20 or len(valid) != len(valid_base):
        raise RuntimeError("expected all 20 task/row episodes with matched eligibility")
    lines = [
        "# 2026-12-11 L10 新盲测 row 30–31", "",
        "π0.5 采集十任务、两个布局，共 20 个回合。row 30、31 不参与本轮关系训练、阈值选择或锚点选择。",
        "对照模型为 `runs/2026-12-11-l10-hardcase-paired/camera_atoms.pt`；新模型仅重训",
        "摩卡壶 1、杯入微波炉、布丁在盘右侧、书本入收纳格四个关系头。训练加入 row 48、49 的困难样本。",
        "", f"![十任务新盲测]({FIGURE.name})", "",
        "## 结果", "",
        "严格窗口要求注入前后各 15 步、每 5 步采样的所有目标关系都与同期真值一致。",
        f"有效注入 {len(valid)}/20；对照模型 "
        f"{sum(item['all_samples_correct'] for item in valid_base)}/{len(valid_base)}，"
        f"新模型 {sum(item['all_samples_correct'] for item in valid)}/{len(valid)} "
        f"({sum(item['all_samples_correct'] for item in valid) / len(valid):.1%})。"
        "四头重训没有带来独立样本增益，80% 目标仍未达到。",
        "", "| 布局 | 任务 | 对照 | 重训 | 注入步 |", "|---:|---|---|---|---:|",
    ]
    for row in (30, 31):
        for task in TASKS:
            key = (row, task)
            names = {"correct": "全对", "error": "有误判", "no injection": "无有效注入"}
            lines.append(f"| {row} | t{task} | {names[state(base[key])]} | "
                         f"{names[state(refined[key])]} | "
                         f"{refined[key].get('injection') or '无'} |")
    lines += ["", "## 错误定位", ""]
    for (row, task), item in sorted(refined.items()):
        if not item["eligible"] or item["all_samples_correct"]:
            continue
        errors = []
        for atom, evidence in item["atoms"].items():
            wrong = [f"{sample['step']}({int(sample['truth'])}->{int(sample['predicted'])}, "
                     f"p={sample['probability']:.3f})"
                     for sample in evidence["pre"] + evidence["post"]
                     if sample["predicted"] is not None and
                     sample["predicted"] != sample["truth"]]
            if wrong:
                errors.append(f"`{atom}`: {', '.join(wrong)}")
        lines.append(f"- row {row} t{task}: {'; '.join(errors)}")
    lines += ["", "四个失败涉及双壶实例归属、篮内物体保持期和书本在收纳格内的姿态变化。",
              "按单帧分类头继续拟合已见布局不足以证明泛化；下一轮应加入目标实例定位、遮挡状态和时序证据。",
              "当前在线恢复与真值框架的十任务恢复率仍未达到同口径验证。",
              "", "原始数据与逐帧评分：`runs/2026-12-11-l10-blind30-31/`；"
              "重训权重：`runs/2026-12-11-l10-v4-blind30/camera_atoms.pt`。",
    ]
    REPORT.write_text("\n".join(lines) + "\n")
    print(REPORT)


if __name__ == "__main__":
    main()
