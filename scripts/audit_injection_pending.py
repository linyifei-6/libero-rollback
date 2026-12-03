#!/usr/bin/env python
"""Audit: injection invalidated a *pending* goal (l10 t033 s2 class).

For each B-phase summary, compare ``injection.goal_before`` with
``injection.goal_after`` on the pending goal indices.  A case where a pending
atom was true before injection and false after is not a valid swap-in: the
injection broke a goal it was not supposed to touch.  C0 controls are exempt.

Usage:
    python scripts/audit_injection_pending.py --root <formal-root> [...] --output <dir>
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def broken_indices(row: dict) -> list[int]:
    if str(row.get("level", "")).upper() == "C0":
        return []
    injection = row.get("injection") or {}
    before = injection.get("goal_before")
    after = injection.get("goal_after")
    if not before or not after:
        return []
    pending = row.get("pending_goal_indices") or []
    return [
        idx
        for idx in pending
        if idx < len(before) and before[idx] and (idx >= len(after) or not after[idx])
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", action="append", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("experiments/audit-injection-pending"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    rows = []
    for root in args.root:
        for path in sorted(root.glob("*/b/r*/**/summary.json")):
            if "seed-" not in str(path):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            broken = broken_indices(data)
            if not broken:
                continue
            rows.append(
                {
                    "root": str(root),
                    "model": path.parts[len(root.parts)],
                    "init": data.get("init_row"),
                    "case_id": data.get("case_id"),
                    "level": data.get("level"),
                    "target": data.get("target"),
                    "case_valid": data.get("case_valid"),
                    "recovered": data.get("recovered"),
                    "success": data.get("success"),
                    "broken_indices": ",".join(map(str, broken)),
                }
            )

    out = args.output / "pending-broken.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ["case_id"])
        writer.writeheader()
        writer.writerows(rows)
    valid = [row for row in rows if row["case_valid"]]
    print(f"pending-broken cases: {len(rows)} (valid=True: {len(valid)}) -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
