#!/usr/bin/env python3
"""Build a side-by-side review page for ablation runs.

Given one run directory per condition, join episodes by ``case_id`` and emit an
HTML page with the four videos of each case and a compact verdict table.

Example::

    python scripts/build_ablation_report.py \\
        --condition dynamic=runs/abl-dyn \\
        --condition static=runs/abl-static \\
        --condition arm=runs/abl-arm \\
        --condition cold=runs/abl-cold \\
        --output runs/abl-report/index.html
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path


def load_run(root: Path, seed: int) -> dict[str, dict]:
    episodes: dict[str, dict] = {}
    for path in sorted(root.rglob(f"seed-{seed}/summary.json")):
        summary = json.loads(path.read_text(encoding="utf-8"))
        case_id = summary.get("case_id") or path.parent.parent.name
        video = (path.parent / "video.mp4")
        summary["_dir"] = str(path.parent)
        summary["_video"] = str(video) if video.is_file() else None
        episodes[case_id] = summary
    return episodes


def relative(path: str | None, base: Path) -> str | None:
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(base).as_posix()
    except ValueError:
        return Path(path).as_posix()


def cell(summary: dict | None, base: Path, label: str) -> str:
    if summary is None:
        return '<td class="missing">—</td>'
    success = summary.get("success")
    if success is True:
        badge = '<span class="pass">success</span>'
    elif success is False:
        badge = '<span class="fail">fail</span>'
    else:
        badge = '<span class="na">n/a</span>'
    steps = summary.get("steps")
    term = summary.get("termination") or summary.get("status") or ""
    video = relative(summary.get("_video"), base)
    link = f'<a href="{html.escape(video)}">video</a>' if video else ""
    stop = summary.get("stop_reason")
    injected = summary.get("injection_step")
    meta = []
    if injected is not None:
        meta.append(f"inject@{injected}")
    if stop:
        meta.append(str(stop))
    return (
        f'<td>{badge}<div class="small">{html.escape(label)}: '
        f'{html.escape(str(steps))} steps · {html.escape(str(term))}</div>'
        f'<div class="small">{html.escape(", ".join(meta))}</div>{link}</td>'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--condition",
        action="append",
        required=True,
        metavar="NAME=DIR",
        help="condition label and run directory (repeatable)",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--title", default="LIBERO-Rollback ablation review")
    args = parser.parse_args()

    conditions: list[tuple[str, dict[str, dict]]] = []
    for spec in args.condition:
        name, _, directory = spec.partition("=")
        root = Path(directory).expanduser().resolve()
        conditions.append((name, load_run(root, args.seed)))

    all_cases = sorted({case for _, run in conditions for case in run})
    base = args.output.resolve().parent

    rows = []
    for case_id in all_cases:
        cells = "".join(
            cell(run.get(case_id), base, name) for name, run in conditions
        )
        rows.append(
            f"<tr><th class='case'>{html.escape(case_id)}</th>{cells}</tr>"
        )

    header = "".join(f"<th>{html.escape(name)}</th>" for name, _ in conditions)
    doc = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>{html.escape(args.title)}</title>
<style>
body {{ font-family: -apple-system, "Segoe UI", "Noto Sans SC", sans-serif;
       margin: 24px; color: #1d2129; background: #f7f8fa; }}
h1 {{ font-size: 20px; }}
table {{ border-collapse: collapse; width: 100%; background: #fff; }}
th, td {{ border: 1px solid #e3e6eb; padding: 8px 10px; vertical-align: top;
          font-size: 13px; text-align: left; }}
th {{ background: #f0f3f7; position: sticky; top: 0; }}
th.case {{ width: 260px; font-family: ui-monospace, monospace; font-size: 12px; }}
.small {{ color: #6b7280; font-size: 11px; margin-top: 3px; }}
.pass {{ color: #0a7a35; font-weight: 600; }}
.fail {{ color: #b42318; font-weight: 600; }}
.na {{ color: #6b7280; }}
.missing {{ color: #c0c4cc; text-align: center; }}
.note {{ margin: 12px 0 18px; color: #4b5563; font-size: 13px; }}
a {{ color: #2563eb; }}
</style></head><body>
<h1>{html.escape(args.title)}</h1>
<p class="note">seed={args.seed} · cases={len(all_cases)} · conditions:
{html.escape(", ".join(name for name, _ in conditions))}。
每个条件是同一 case 的一次独立 episode；视频为本机相对路径。</p>
<table><thead><tr><th class="case">case</th>{header}</tr></thead>
<tbody>{''.join(rows)}</tbody></table>
</body></html>
"""
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(doc, encoding="utf-8")
    print(f"wrote {args.output} ({len(all_cases)} cases, {len(conditions)} conditions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
