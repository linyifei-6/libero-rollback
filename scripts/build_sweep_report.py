#!/usr/bin/env python3
"""Aggregate several per-model ablation runs into one review page.

    python scripts/build_sweep_report.py \
        --root experiments/runs/ablation-sweep-XXXX \
        --root experiments/runs/ablation-pi05-det-XXXX \
        --output review/sweep/index.html

A *root* may contain model directories (``<root>/<model>/dyn-all`` …) or be a
single model directory itself.  Conditions are discovered by name, so a model
without a ``warm`` run still shows up.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

CONDITIONS = ("dynamic", "base", "static", "arm", "cold", "warm")
# Directory keys stay stable (dyn-all/static/...) so existing runs remain readable;
# only the human-facing names change to the LIBERO-Plus vocabulary.
LABELS = {
    "dynamic": "rollback",
    "base": "base",
    "static": "move",
    "arm": "arm",
    "cold": "cold",
    "warm": "warm",
}
DIRS = {
    "dynamic": "dyn-all",
    "base": "base",
    "static": "static",
    "arm": "arm",
    "cold": "cold",
    "warm": "warm",
}


def load_condition(model_dir: Path, condition: str) -> dict[str, dict]:
    directory = model_dir / DIRS[condition]
    episodes: dict[str, dict] = {}
    by_task: dict[tuple, dict] = {}
    if not directory.is_dir():
        return {"cases": episodes, "by_task": by_task}
    for path in directory.rglob("seed-*/summary.json"):
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        case_id = summary.get("case_id") or path.parent.parent.name
        episodes[case_id] = summary
        by_task[(summary.get("suite"), summary.get("task_idx"))] = summary
    return {"cases": episodes, "by_task": by_task}


def model_dirs(root: Path) -> list[Path]:
    if (root / "dyn-all").is_dir() or (root / "base").is_dir():
        return [root]
    return sorted(
        child for child in root.iterdir() if child.is_dir() and (child / "dyn-all").is_dir()
    )


def counts(model_dir: Path) -> dict:
    data = {condition: load_condition(model_dir, condition) for condition in CONDITIONS}
    dynamic = data["dynamic"]["cases"]
    cases = sorted(dynamic)
    out = {"n": len(cases), "per": {}, "matrix": {}}
    for condition in CONDITIONS:
        run = data[condition]
        if condition == "base":
            tasks: dict[tuple, bool] = {}
            for case_id in cases:
                task = (dynamic[case_id].get("suite"), dynamic[case_id].get("task_idx"))
                summary = run["by_task"].get(task)
                if summary is not None:
                    tasks[task] = summary.get("success") is True
            ok = sum(1 for value in tasks.values() if value)
            total = len(tasks)
        else:
            ok = sum(1 for s in run["cases"].values() if s.get("success") is True)
            total = len(run["cases"])
        out["per"][condition] = (ok, total)
    for case_id in cases:
        row = {}
        for condition in CONDITIONS:
            run = data[condition]
            summary = run["cases"].get(case_id)
            if summary is None:
                summary = run["by_task"].get(
                    (dynamic[case_id].get("suite"), dynamic[case_id].get("task_idx"))
                )
            row[condition] = None if summary is None else summary.get("success")
        out["matrix"][case_id] = row
    return out


def badge(value) -> str:
    if value is True:
        return '<span class="pass">●</span>'
    if value is False:
        return '<span class="fail">○</span>'
    return '<span class="na">·</span>'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", required=True, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--title", default="LIBERO-Rollback ablation sweep")
    args = parser.parse_args()

    models: list[tuple[str, Path, dict]] = []
    for root in args.root:
        for model_dir in model_dirs(root.expanduser().resolve()):
            models.append((model_dir.name, model_dir, counts(model_dir)))

    out_dir = args.output.resolve().parent

    def href(path: Path) -> str:
        import os

        return Path(os.path.relpath(path, out_dir)).as_posix()

    summary_rows = []
    for name, model_dir, data in models:
        cells = "".join(
            f'<td>{data["per"][c][0]}/{data["per"][c][1]}</td>' for c in CONDITIONS
        )
        report = model_dir / "report" / "index.html"
        link = (
            f'<a href="{html.escape(href(report))}">report</a>'
            if report.is_file()
            else "—"
        )
        summary_rows.append(
            f"<tr><th>{html.escape(name)}</th>{cells}<td>{data['n']}</td>"
            f"<td>{link}</td></tr>"
        )

    detail_blocks = []
    for name, _, data in models:
        header = "".join(f"<th>{LABELS[c]}</th>" for c in CONDITIONS)
        rows = []
        for case_id, row in data["matrix"].items():
            cells = "".join(f"<td>{badge(row[c])}</td>" for c in CONDITIONS)
            rows.append(f"<tr><th class='case'>{html.escape(case_id)}</th>{cells}</tr>")
        detail_blocks.append(
            f"<details><summary>{html.escape(name)} · {data['n']} cases</summary>"
            f"<table><thead><tr><th class='case'>case</th>{header}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></details>"
        )

    header = "".join(f"<th>{LABELS[c]}</th>" for c in CONDITIONS)
    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>{html.escape(args.title)}</title><style>
body{{font-family:-apple-system,"Segoe UI","Noto Sans SC",sans-serif;margin:24px;background:#f7f8fa;color:#1d2129}}
table{{border-collapse:collapse;background:#fff;margin:8px 0 18px}}
th,td{{border:1px solid #e3e6eb;padding:6px 10px;font-size:13px;text-align:center}}
th{{background:#f0f3f7}} th.case{{text-align:left;font-family:ui-monospace,monospace;font-size:12px}}
.pass{{color:#0a7a35;font-weight:700}} .fail{{color:#b42318;font-weight:700}} .na{{color:#9aa0a6}}
summary{{cursor:pointer;margin:8px 0;font-weight:600}} a{{color:#2563eb}}
.note{{color:#4b5563;font-size:13px}}
</style></head><body>
<h1>{html.escape(args.title)}</h1>
<p class="note">● 成功 · ○ 失败 · · 缺数据。每格是该条件下成功的 case 数 / 已有 case 数；
base 是同任务 C0（每任务一条，按 task 配对）。点开模型看逐 case 矩阵。</p>
<table><thead><tr><th>model</th>{header}<th>cases</th><th>report</th></tr></thead>
<tbody>{''.join(summary_rows)}</tbody></table>
{''.join(detail_blocks)}
</body></html>
"""
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(doc, encoding="utf-8")
    print(f"wrote {args.output} ({len(models)} models)")
    for name, _, data in models:
        print(name, {c: data["per"][c][0] for c in CONDITIONS}, "cases", data["n"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
