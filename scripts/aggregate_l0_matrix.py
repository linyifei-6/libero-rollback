"""Aggregate the L0 pi05 matrix (case x seed/init_row) into paired statistics."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def load_conditions(root: Path) -> dict[str, list[dict]]:
    conditions: dict[str, list[dict]] = {}
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        rows: list[dict] = []
        for summary_path in sorted(directory.rglob("summary.json")):
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            config = summary.get("config", {})
            rows.append(
                {
                    "case_id": summary.get("case_id"),
                    "suite": summary.get("suite"),
                    "status": summary.get("status"),
                    "triggered": summary.get("injection_step") is not None,
                    "recovered": summary.get("recovered"),
                    "steps": summary.get("steps"),
                    "injection_step": summary.get("injection_step"),
                    "repair_steps_used": summary.get("repair_steps_used"),
                    "elapsed_s": summary.get("elapsed_s"),
                    "seed": config.get("seed"),
                    "init_row": config.get("init_row"),
                }
            )
        if rows:
            conditions[directory.name] = rows
    return conditions


def cell(row: dict | None) -> str:
    if row is None:
        return "-"
    if row["status"] != "ok":
        return "ERR"
    if row["recovered"]:
        return f"✅{row['steps']}"
    if row["triggered"]:
        return f"❌{row['steps']}"
    return "未触发"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    args.out = args.out or (args.root / "summary")

    conditions = load_conditions(args.root)
    if not conditions:
        raise SystemExit(f"no condition directories under {args.root}")

    names = list(conditions)
    by_key = {
        name: {(row["case_id"], row["seed"], row["init_row"]): row for row in rows}
        for name, rows in conditions.items()
    }

    cases = sorted({row["case_id"] for rows in conditions.values() for row in rows})
    suites = sorted({row["suite"] for rows in conditions.values() for row in rows if row["suite"]})

    stats: dict[str, dict] = {}
    for name, rows in conditions.items():
        ok = [row for row in rows if row["status"] == "ok"]
        triggered = [row for row in ok if row["triggered"]]
        recovered = [row for row in triggered if row["recovered"]]
        stats[name] = {
            "cases": len(rows),
            "ok": len(ok),
            "triggered": len(triggered),
            "trigger_rate": round(len(triggered) / max(1, len(rows)), 4),
            "recovered": len(recovered),
            "recovery_rate_triggered": round(len(recovered) / max(1, len(triggered)), 4),
            "recovery_rate_all": round(len(recovered) / max(1, len(rows)), 4),
            "mean_steps": round(
                sum(row["steps"] for row in ok) / max(1, len(ok)), 1
            ),
            "mean_elapsed_s": round(
                sum(row["elapsed_s"] or 0 for row in ok) / max(1, len(ok)), 2
            ),
        }

    # Paired seed comparison: same (case, init_row), different seed.
    paired: list[dict] = []
    for case_id in cases:
        for init_row in sorted({row["init_row"] for rows in conditions.values() for row in rows}):
            by_seed = {
                seed: row
                for rows in by_key.values()
                for (cid, seed, init), row in rows.items()
                if cid == case_id and init == init_row
            }
            if len(by_seed) < 2:
                continue
            seed_a, seed_b = sorted(by_seed)[:2]
            a, b = by_seed[seed_a], by_seed[seed_b]
            paired.append(
                {
                    "case_id": case_id,
                    "init_row": init_row,
                    "seed_a": a["seed"],
                    "seed_b": b["seed"],
                    "recovered_a": bool(a["recovered"]),
                    "recovered_b": bool(b["recovered"]),
                    "agreement": bool(a["recovered"]) == bool(b["recovered"]),
                }
            )

    verdict = Counter(
        "both" if row["recovered_a"] and row["recovered_b"]
        else "neither" if not row["recovered_a"] and not row["recovered_b"]
        else "one"
        for row in paired
    )

    payload = {
        "root": str(args.root),
        "conditions": stats,
        "cases": cases,
        "suites": suites,
        "paired": paired,
        "paired_verdict": dict(verdict),
        "table": {
            name: {
                case_id: next(
                    (cell(row) for row in conditions[name] if row["case_id"] == case_id), "-"
                )
                for case_id in cases
            }
            for name in names
        },
    }

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "matrix.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# L0 pi05 矩阵：seed / init_row 配对统计",
        "",
        f"- root: `{args.root}`",
        f"- cases: {len(cases)}，conditions: {', '.join(names)}",
        "",
        "## 逐 case 结果",
        "",
        "| case | suite | " + " | ".join(names) + " |",
        "|---|---|" + "---|" * len(names),
    ]
    suite_of = {row["case_id"]: row["suite"] for rows in conditions.values() for row in rows}
    for case_id in cases:
        cells = [payload["table"][name][case_id] for name in names]
        lines.append(f"| {case_id} | {suite_of.get(case_id)} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 条件汇总",
        "",
        "| condition | cases | ok | triggered | trigger% | recovered | "
        "recovery%(triggered) | mean steps | mean s |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in names:
        s = stats[name]
        lines.append(
            f"| {name} | {s['cases']} | {s['ok']} | {s['triggered']} | "
            f"{s['trigger_rate']:.0%} | {s['recovered']} | "
            f"{s['recovery_rate_triggered']:.0%} | {s['mean_steps']} | {s['mean_elapsed_s']} |"
        )
    agree = verdict.get("both", 0) + verdict.get("neither", 0)
    lines += [
        "",
        "## 配对（同 case/init_row，不同 seed）",
        "",
        f"- 配对 case 数：{len(paired)}；一致：{agree}，"
        f"不一致：{verdict.get('one', 0)}"
        f"（both={verdict.get('both', 0)}, "
        f"neither={verdict.get('neither', 0)}, one={verdict.get('one', 0)}）",
        "",
        "| case | init | seed A | seed B | A rec | B rec | 一致 |",
        "|---|---:|---:|---:|---|---|---|",
    ]
    for row in paired:
        lines.append(
            f"| {row['case_id']} | {row['init_row']} | {row['seed_a']} | {row['seed_b']} | "
            f"{row['recovered_a']} | {row['recovered_b']} | {row['agreement']} |"
        )
    (args.out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[aggregate] conditions={len(names)} cases={len(cases)} paired={len(paired)}")
    print(f"[aggregate] out -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
