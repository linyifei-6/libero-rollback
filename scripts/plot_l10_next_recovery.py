"""Plot paired L10 recovery outcomes from saved verification and event logs."""

import json
from pathlib import Path

import matplotlib.pyplot as plt


ROOT = Path("runs")
REPORT = Path("reports/2026-12-11-l10-next-recovery.png")
CASES = [(31, task) for task in ("000", "033", "078", "133", "137", "145", "158", "193", "237", "276")]
ANCHORS = ("start", "touch", "oracle")


def load(row, task, anchor):
    target = "g" if task == "276" else "both"
    case = f"b-l10-t{task}-{target}-l0"
    episode = (ROOT / f"2026-12-11-l10-recovery-next-{anchor}" / str(row)
               / "l10" / case / f"seed-{4000 + row}")
    verification = episode / "paired-verification.json"
    if not verification.exists():
        return None
    result = json.loads(verification.read_text())
    events = [json.loads(line) for line in (episode / "reanchor.jsonl").read_text().splitlines()]
    alarm = next((event["step"] for event in events
                  if event["event"] == "suspected_rollback"), None)
    chosen = next((event.get("candidate") for event in events
                   if event["event"] == "selected"), None)
    return result, alarm, chosen


def main():
    fig, ax = plt.subplots(figsize=(11, 8.5))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#f7f9fb")
    colors = {"valid recovered": "#167d55", "valid failed": "#bd6e1c",
              "early alarm": "#a8a8a8", "missing": "#e8e8e8"}
    for i, (row, task) in enumerate(CASES):
        for j, anchor in enumerate(ANCHORS):
            record = load(row, task, anchor)
            y = len(CASES) - i
            x = j
            if record is None:
                category, label = "missing", "—"
            else:
                result, alarm, selected = record
                valid = (alarm is not None and alarm >= result["source_injection"])
                category = ("early alarm" if not valid else
                            "valid recovered" if result["recovered"] else "valid failed")
                label = ("✓" if result["recovered"] else "×")
                if selected:
                    label += f"  {selected.replace('frame-', '#')}"
                if not valid:
                    label += "  early"
            ax.scatter(x, y, s=1100, marker="s", color=colors[category],
                       edgecolors="white", linewidths=2)
            ax.text(x, y, label, ha="center", va="center", fontsize=8,
                    color="white" if category in ("valid recovered", "valid failed") else "#333")
    ax.set_xlim(-.55, 2.55)
    ax.set_ylim(.4, len(CASES) + .6)
    ax.set_xticks(range(3), ["Start", "Observed contact", "Truth contact"])
    ax.set_yticks(range(len(CASES), 0, -1),
                  [f"row {row} / t{task}" for row, task in CASES])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("L10 paired recovery: same injection state", loc="left", fontsize=15)
    fig.text(.11, .02, "✓ recovered   × failed   #N selected frame   early = alarm before injection",
             color="#555", fontsize=9)
    fig.tight_layout(rect=(0, .04, 1, 1))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(REPORT, dpi=180)
    print(REPORT)


if __name__ == "__main__":
    main()
