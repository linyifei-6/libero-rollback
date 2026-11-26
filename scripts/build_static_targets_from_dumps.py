#!/usr/bin/env python3
"""Merge per-episode ``state/injection.json`` dumps into a ``--static-targets`` file.

Each ``--dump-state`` run writes::

    <output>/<suite>/<case_id>/seed-<seed>/state/injection.json

with a ``static_target`` block (``{"free": {...}, "joint": {...}}``).  Static
control runs consume a single JSON mapping ``case_id -> static_target``; this
script collects those blocks.

Usage::

    python scripts/build_static_targets_from_dumps.py runs/ablation-dump \\
        --output runs/ablation-static-targets.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def collect(root: Path) -> dict[str, dict]:
    targets: dict[str, dict] = {}
    for path in sorted(root.rglob("state/injection.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        case_id = payload.get("case_id")
        block = payload.get("static_target")
        if not case_id or not block:
            continue
        if not block.get("free") and not block.get("joint"):
            continue
        targets[case_id] = block
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="dump run directory (or several)", nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    merged: dict[str, dict] = {}
    for run in args.run:
        merged.update(collect(run.expanduser().resolve()))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(merged)} case targets -> {args.output}")
    for case_id in sorted(merged)[:5]:
        print(f"  {case_id}")
    if len(merged) > 5:
        print(f"  ... ({len(merged) - 5} more)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
