"""Select per-atom heads from several trained checkpoints using only dev scores.

Using only the development split keeps the held-out evaluation untouched.  Each
candidate checkpoint records ``dev_by_suite`` in ``results.json``; the atom with
the higher worst-suite balanced accuracy wins (ties prefer the later candidate,
which saw more layouts).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch


def worst(score: dict) -> float:
    values = [value["balanced_accuracy"] for value in (score or {}).values()
              if value.get("balanced_accuracy") is not None]
    return min(values) if values else 0.0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidates", nargs="+", required=True,
                        help="checkpoint directories in priority order (later wins ties)")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    chosen: dict[tuple, dict] = {}
    provenance = {}
    results = {}
    for directory in args.candidates:
        root = Path(directory)
        payload = torch.load(root / "camera_atoms.pt", map_location="cpu",
                             weights_only=True)
        by_atom = {tuple(atom["atom"]): atom for atom in payload["atoms"]}
        entries = {tuple(item["atom"]): item for item in json.loads(
            (root / "results.json").read_text())}
        for atom, item in by_atom.items():
            score = worst((entries.get(atom) or {}).get("dev_by_suite") or {})
            previous = chosen.get(atom)
            if previous is None or score >= previous["score"]:
                chosen[atom] = dict(atom=item, score=score, root=str(root))
                results[atom] = dict(entries.get(atom) or {}, selected_from=str(root),
                                     dev_worst=score)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    torch.save({"atoms": [item["atom"] for item in chosen.values()]},
               output / "camera_atoms.pt")
    (output / "results.json").write_text(json.dumps(list(results.values()), indent=2))
    provenance = {atom_name: {"from": item["root"], "dev_worst": item["score"]}
                  for atom_name, item in ((k, v) for k, v in chosen.items())}
    (output / "selection.json").write_text(json.dumps(
        {"candidates": args.candidates,
         "atoms": [{"atom": list(atom), **meta} for atom, meta in
                   sorted(provenance.items(), key=lambda pair: pair[0])]}, indent=2))
    print(json.dumps({"atoms": len(chosen),
                      "from": {root: sum(1 for item in chosen.values()
                                         if item["root"] == root)
                               for root in args.candidates}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
