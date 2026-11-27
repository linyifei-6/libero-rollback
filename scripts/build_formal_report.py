#!/usr/bin/env python3
"""Aggregate the formal B+C x 3-init run into an HTML/CSV report.

    python scripts/build_formal_report.py --root experiments/formal-3init-XXXX

Reads every ``episodes.jsonl`` under ``<root>/<model>/{b,c}/r<init>/`` and
reports, per model/init/phase: episode count, trigger rate, valid count,
recovery rate (valid rollback cases) and success rate, with Wilson 95% CI.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
from pathlib import Path


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float, float]:
    if n <= 0:
        return (0.0, 0.0, 0.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (p, max(0.0, centre - margin), min(1.0, centre + margin))


def load_episodes(init_dir: Path) -> dict[str, dict]:
    episodes: dict[str, dict] = {}
    for path in init_dir.rglob("episodes.jsonl"):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                case_id = row.get("case_id")
                if case_id:
                    episodes[case_id] = row
        except OSError:
            continue
    return episodes


def summarise(episodes: dict[str, dict]) -> dict:
    n = len(episodes)
    trigger = sum(1 for row in episodes.values() if row.get("trigger_reached") is True)
    valid = [row for row in episodes.values() if row.get("case_valid") is True]
    rollback = [row for row in valid if str(row.get("level", "")).upper() != "C0"]
    recovered = sum(1 for row in rollback if row.get("recovered") is True)
    succeeded = sum(1 for row in rollback if row.get("success") is True)
    return {
        "n": n,
        "trigger": trigger,
        "valid": len(valid),
        "rollback": len(rollback),
        "recovered": recovered,
        "succeeded": succeeded,
    }


def pct(value: float) -> str:
    return f"{100 * value:.1f}%"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--title", default="LIBERO-Rollback formal 3-init main table")
    args = parser.parse_args()

    root = args.root.resolve()
    rows: list[dict] = []
    for model_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for phase, label in (("b", "B completion"), ("c", "C in-execution")):
            phase_dir = model_dir / phase
            if not phase_dir.is_dir():
                continue
            for init_dir in sorted(phase_dir.glob("r*")):
                init = init_dir.name[1:]
                stats = summarise(load_episodes(init_dir))
                if stats["n"] == 0:
                    continue
                rec_p, rec_lo, rec_hi = wilson(stats["recovered"], stats["rollback"])
                suc_p, suc_lo, suc_hi = wilson(stats["succeeded"], stats["rollback"])
                trig_p, _, _ = wilson(stats["trigger"], stats["n"])
                rows.append(
                    {
                        "model": model_dir.name,
                        "phase": label,
                        "init": init,
                        **stats,
                        "trigger_rate": trig_p,
                        "recovery": rec_p,
                        "recovery_lo": rec_lo,
                        "recovery_hi": rec_hi,
                        "success": suc_p,
                        "success_lo": suc_lo,
                        "success_hi": suc_hi,
                    }
                )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    csv_path = args.output.with_suffix(".csv")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else ["model"])
        writer.writeheader()
        writer.writerows(rows)

    body = []
    for row in rows:
        body.append(
            "<tr>"
            f"<th>{html.escape(row['model'])}</th>"
            f"<td>{html.escape(row['phase'])}</td>"
            f"<td>{html.escape(row['init'])}</td>"
            f"<td>{row['n']}</td>"
            f"<td>{pct(row['trigger_rate'])}</td>"
            f"<td>{row['valid']}</td>"
            f"<td>{row['rollback']}</td>"
            f"<td>{pct(row['recovery'])} [{pct(row['recovery_lo'])}, {pct(row['recovery_hi'])}]</td>"
            f"<td>{pct(row['success'])} [{pct(row['success_lo'])}, {pct(row['success_hi'])}]</td>"
            "</tr>"
        )

    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>{html.escape(args.title)}</title><style>
body{{font-family:-apple-system,"Segoe UI","Noto Sans SC",sans-serif;margin:24px;background:#f7f8fa}}
table{{border-collapse:collapse;background:#fff}}
th,td{{border:1px solid #e3e6eb;padding:6px 9px;font-size:13px}}
th{{background:#f0f3f7;text-align:left}} td{{text-align:right}}
</style></head><body>
<h1>{html.escape(args.title)}</h1>
<p>root: {html.escape(str(root))}｜recovery/success 的分母是 valid 且 level≠C0 的 rollback case；
trigger 的分母是全部 episode。区间为 Wilson 95%。</p>
<table><thead><tr><th>model</th><th>phase</th><th>init</th><th>n</th><th>trigger</th>
<th>valid</th><th>rollback</th><th>recovery [95%]</th><th>success [95%]</th></tr></thead>
<tbody>{''.join(body)}</tbody></table>
<p>CSV: {html.escape(str(csv_path))}</p>
</body></html>
"""
    args.output.write_text(doc, encoding="utf-8")
    print(f"wrote {args.output} ({len(rows)} rows) and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
