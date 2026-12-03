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


def is_mixed_case(row: dict) -> bool:
    """Revoked set is not a subset of the goal (pre / t030 mixed 'both').

    Those cases can be success=True while recovered=False; they are excluded
    from the strict slice and reported as a separate count.
    """

    target = str(row.get("target", ""))
    case_id = str(row.get("case_id", ""))
    if target == "pre":
        return True
    return target == "both" and case_id.startswith("b-goal-t030-")


def pending_broken(row: dict) -> bool:
    """Injection invalidated a pending goal that was true before it.

    For l10 t033 ``s2`` cases the injection only moves the drawer joint but can
    also break ``(in bowl drawer)``; such an episode is not a valid swap-in for
    the pending goal.  C0 control cases are exempt (no injection).
    """

    if str(row.get("level", "")).upper() == "C0":
        return False
    injection = row.get("injection") or {}
    before = injection.get("goal_before")
    after = injection.get("goal_after")
    if not before or not after:
        return False
    pending = row.get("pending_goal_indices") or []
    for idx in pending:
        if idx < len(before) and before[idx] and (idx >= len(after) or not after[idx]):
            return True
    return False


def summarise(episodes: dict[str, dict]) -> dict:
    n = len(episodes)
    trigger = sum(1 for row in episodes.values() if row.get("trigger_reached") is True)
    pending_bad = [row for row in episodes.values() if pending_broken(row)]
    valid = [
        row
        for row in episodes.values()
        if row.get("case_valid") is True and not pending_broken(row)
    ]
    rollback = [row for row in valid if str(row.get("level", "")).upper() != "C0"]
    # C0 baseline must NOT be filtered by case_valid: a C0 that never solves the
    # task has case_valid=False, and filtering would turn the baseline into a
    # conditional "given it triggered" rate (biased to 100%).
    c0 = [
        row
        for row in episodes.values()
        if str(row.get("level", "")).upper() == "C0"
    ]
    mixed = [row for row in rollback if is_mixed_case(row)]
    strict = [row for row in rollback if not is_mixed_case(row)]
    recovered = sum(1 for row in rollback if row.get("recovered") is True)
    succeeded = sum(1 for row in rollback if row.get("success") is True)
    recovered_strict = sum(1 for row in strict if row.get("recovered") is True)
    succeeded_strict = sum(1 for row in strict if row.get("success") is True)
    return {
        "n": n,
        "pending_broken": len(pending_bad),
        "trigger": trigger,
        "valid": len(valid),
        "rollback": len(rollback),
        "c0": len(c0),
        "c0_success": sum(1 for row in c0 if row.get("success") is True),
        "mixed": len(mixed),
        "strict": len(strict),
        "recovered": recovered,
        "succeeded": succeeded,
        "recovered_strict": recovered_strict,
        "succeeded_strict": succeeded_strict,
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
                rec_s, rec_s_lo, rec_s_hi = wilson(
                    stats["recovered_strict"], stats["strict"]
                )
                suc_s, suc_s_lo, suc_s_hi = wilson(
                    stats["succeeded_strict"], stats["strict"]
                )
                trig_p, _, _ = wilson(stats["trigger"], stats["n"])
                c0_p, c0_lo, c0_hi = wilson(stats["c0_success"], stats["c0"])
                rows.append(
                    {
                        "model": model_dir.name,
                        "phase": label,
                        "init": init,
                        **stats,
                        "trigger_rate": trig_p,
                        "c0_rate": c0_p,
                        "c0_rate_lo": c0_lo,
                        "c0_rate_hi": c0_hi,
                        "delta_vs_c0_pp": 100.0 * (rec_s - c0_p),
                        "recovery": rec_p,
                        "recovery_lo": rec_lo,
                        "recovery_hi": rec_hi,
                        "success": suc_p,
                        "success_lo": suc_lo,
                        "success_hi": suc_hi,
                        "recovery_strict": rec_s,
                        "recovery_strict_lo": rec_s_lo,
                        "recovery_strict_hi": rec_s_hi,
                        "success_strict": suc_s,
                        "success_strict_lo": suc_s_lo,
                        "success_strict_hi": suc_s_hi,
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
            f"<td>{row['mixed']}</td>"
            f"<td>{row['strict']}</td>"
            f"<td>{row['c0']}</td>"
            f"<td>{pct(row['c0_rate'])} [{pct(row['c0_rate_lo'])}, {pct(row['c0_rate_hi'])}]</td>"
            f"<td>{pct(row['recovery'])} [{pct(row['recovery_lo'])}, {pct(row['recovery_hi'])}]</td>"
            f"<td>{pct(row['success'])} [{pct(row['success_lo'])}, {pct(row['success_hi'])}]</td>"
            f"<td>{pct(row['recovery_strict'])} [{pct(row['recovery_strict_lo'])}, {pct(row['recovery_strict_hi'])}]</td>"
            f"<td>{pct(row['success_strict'])} [{pct(row['success_strict_lo'])}, {pct(row['success_strict_hi'])}]</td>"
            f"<td>{row['delta_vs_c0_pp']:+.1f}</td>"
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
<th>valid</th><th>rollback</th><th>mixed</th><th>strict</th>
<th>C0 n</th><th>C0 success</th>
<th>recovery(all)</th><th>success(all)</th><th>recovery(strict)</th><th>success(strict)</th>
<th>Δ vs C0 (pp)</th>
</tr></thead>
<tbody>{''.join(body)}</tbody></table>
<p>mixed = 撤销集合不包含于 goal 的 case（pre 4 + t030 both 7），strict 为剔除后的 431 条口径。
C0 = 同一 B 矩阵内的 no-op 对照（每任务 1 条），是 recovery 的基线；Δ = recovery(strict) − C0 success。</p>
<p>CSV: {html.escape(str(csv_path))}</p>
</body></html>
"""
    args.output.write_text(doc, encoding="utf-8")
    print(f"wrote {args.output} ({len(rows)} rows) and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
