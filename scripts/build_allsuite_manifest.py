"""Build the auditable all-suite data/training manifest for the report."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, action="append", required=True)
    parser.add_argument("--train-rows", required=True,
                        help="goal=...;object=...;spatial=...;l10=...")
    parser.add_argument("--dev-rows", required=True)
    parser.add_argument("--test-rows", required=True)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    def parse(text):
        result = {}
        for chunk in filter(None, text.split(";")):
            suite, values = chunk.split("=", 1)
            result[suite] = [int(value) for value in values.split(",")]
        return result

    splits = {"train": parse(args.train_rows), "dev": parse(args.dev_rows),
              "test": parse(args.test_rows)}
    episodes = []
    for root in args.data:
        for summary in sorted(root.glob("*/*/*/seed-*/summary.json")):
            try:
                info = json.loads(summary.read_text())
            except json.JSONDecodeError:
                continue
            suite = str(info.get("suite") or "")
            row = int(info.get("init_row", -1))
            split = next((name for name, mapping in splits.items()
                          if suite in mapping and row in mapping[suite]), None)
            if split is None:
                continue
            episodes.append(dict(suite=suite, case=info.get("case_id"), row=row,
                                 split=split, seed=info.get("seed"),
                                 status=info.get("status"),
                                 success=bool(info.get("success_ever")),
                                 valid=bool(info.get("case_valid")),
                                 injection_step=info.get("injection_step"),
                                 atoms=[" ".join(atom) for atom in
                                        (info.get("goal_atoms") or [])],
                                 path=str(summary.parent)))
    summary = {}
    for suite in ("goal", "object", "spatial", "l10"):
        rows = [item for item in episodes if item["suite"] == suite]
        summary[suite] = {}
        for split in ("train", "dev", "test"):
            selected = [item for item in rows if item["split"] == split]
            summary[suite][split] = dict(
                rows=sorted(set(item["row"] for item in selected)),
                episodes=len(selected),
                success=sum(1 for item in selected if item["success"]),
                valid=sum(1 for item in selected if item["valid"]),
                cases=sorted({item["case"] for item in selected}),
            )
    payload = dict(splits=splits,
                   summaries=summary,
                   episodes=episodes)
    if args.checkpoint is not None:
        payload["checkpoint"] = dict(
            path=str(args.checkpoint),
            sha256=hashlib.sha256(args.checkpoint.read_bytes()).hexdigest(),
            bytes=args.checkpoint.stat().st_size)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2))
    compact = {suite: {split: {key: value for key, value in data.items()
                               if key != "cases"}
                       for split, data in per.items()}
               for suite, per in summary.items()}
    print(json.dumps({"summary": compact,
                      "checkpoint": payload.get("checkpoint")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
