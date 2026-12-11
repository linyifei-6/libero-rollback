"""Compare observable gripper closures with object grasp truth before goal success."""

import argparse
import csv
import json
from pathlib import Path


def records(path):
    with path.open() as handle:
        for line in handle:
            if line.strip():
                item = json.loads(line)
                if item.get("event") == "step":
                    yield item


def audit(episode):
    summary = json.loads((episode / "summary.json").read_text())
    observations = {item["step"]: item for item in records(episode / "observations.jsonl")
                    if item["phase"] in ("init", "rollout")}
    truth = {item["step"]: item for item in records(episode / "ground_truth.jsonl")
             if item["phase"] in ("init", "rollout")}
    limit = summary.get("injection_step") or summary.get("first_all_done_step") or max(truth)
    closure = []
    previous = False
    for step, observation in sorted(observations.items()):
        if step > limit:
            break
        action = observation.get("action")
        closed = bool(action is not None and action[-1] > 0)
        if closed and not previous:
            closure.append(step)
        previous = closed
    result = []
    for atom in summary.get("goal_atoms", []):
        if atom[0].lower() not in ("on", "in"):
            continue
        name = atom[1].lower()
        grounded = [(step, item) for step, item in sorted(truth.items()) if step <= limit]
        first_true = next((step for step, item in grounded
                           if any(tuple(label["atom"]) == tuple(atom) and label["truth"]
                                  for label in item.get("atoms", []))), None)
        grasp = []
        previous = False
        for step, item in grounded:
            active = any(value for key, value in item.get("grasp_truth", {}).items()
                         if key.startswith(name))
            if active and not previous:
                grasp.append(step)
            previous = active
        eligible = [step for step in grasp if first_true is not None and step < first_true]
        onset = eligible[-1] if eligible else None
        nearby = [step for step in closure if onset is not None and onset - 25 <= step <= onset + 5]
        preceding = [step for step in closure if first_true is not None and step < first_true]
        latest = preceding[-1] if preceding else None
        result.append(dict(case=summary["case_id"], row=summary["init_row"],
                           atom=" ".join(atom), first_true=first_true,
                           grasp_onset=onset, closure=nearby[-1] if nearby else None,
                           gap=onset - nearby[-1] if nearby else None,
                           latest_before_true=latest,
                           latest_matches_grasp=(onset - 25 <= latest <= onset + 5)
                           if latest is not None and onset is not None else None,
                           all_closures=len(closure)))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("runs/2026-12-11-l10-coverage"))
    parser.add_argument("--rows", type=int, nargs="+", default=[40, 41, 42, 43, 44])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    items = []
    for row in args.rows:
        for episode in sorted((args.data / str(row) / "l10").glob("*/seed-*")):
            if (episode / "summary.json").exists():
                items.extend(audit(episode))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=("case", "row", "atom", "first_true",
                                                     "grasp_onset", "closure", "gap",
                                                     "latest_before_true", "latest_matches_grasp",
                                                     "all_closures"))
        writer.writeheader()
        writer.writerows(items)
    print(len(items), "atoms", sum(row["grasp_onset"] is not None for row in items),
          "grounded grasps", sum(row["closure"] is not None for row in items),
          "matched observable closures")


if __name__ == "__main__":
    main()
