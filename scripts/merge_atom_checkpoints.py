"""Merge per-shard ``camera_atoms.pt`` checkpoints and result files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", nargs="+", required=True,
                        help="shard directories or camera_atoms.pt files")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    atoms: dict[tuple, dict] = {}
    results = []
    coverage = []
    for item in args.inputs:
        path = Path(item)
        shard_dir = path if path.is_dir() else path.parent
        checkpoint = shard_dir / "camera_atoms.pt"
        payload = torch.load(checkpoint, map_location="cpu", weights_only=True)
        for atom in payload["atoms"]:
            atoms[tuple(atom["atom"])] = atom
        results_file = shard_dir / "results.json"
        if results_file.exists():
            results.extend(json.loads(results_file.read_text()))
        coverage_file = shard_dir / "coverage.json"
        if coverage_file.exists():
            coverage.extend(json.loads(coverage_file.read_text()).get("atoms") or [])
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    torch.save({"atoms": list(atoms.values())}, output / "camera_atoms.pt")
    (output / "results.json").write_text(json.dumps(results, indent=2))
    (output / "coverage.json").write_text(json.dumps(
        {"atoms": sorted(coverage, key=lambda item: item["atom"])}, indent=2))
    print(json.dumps({"atoms": len(atoms), "results": len(results),
                      "output": str(output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
