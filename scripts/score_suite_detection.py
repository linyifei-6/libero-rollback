"""Score camera atom decisions around valid L0 injections for any LIBERO suite.

Same strict window as the L10 scorer: every 5th step in ``[inj-15, inj)`` and
``[inj, inj+15]`` is predicted from the frozen agentview-only heads; an episode
counts as ``all_samples_correct`` only when *every* sampled goal-atom decision
matches the simulator truth.  The report also keeps the per-atom confusion
counts, which is what separates a real regression from a single hard layout.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import torch

from edge_perception.camera_atoms import CameraAtomClassifier


def rows(path):
    with path.open() as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def score_episode(episode, classifier, cadence=5, window=15):
    summary = json.loads((episode / "summary.json").read_text())
    injection = summary.get("injection_step")
    if injection is None or not summary.get("case_valid"):
        return dict(case=summary["case_id"], row=summary.get("init_row"),
                    suite=summary.get("suite"), eligible=False,
                    reason="no valid injection")
    observations = {(row["phase"], row["step"]): row
                    for row in rows(episode / "observations.jsonl")
                    if row.get("event") == "step"
                    and row.get("images", {}).get("agentview")}
    before, after = {}, {}
    confusion = Counter()
    for row in rows(episode / "ground_truth.jsonl"):
        if row.get("event") != "step" or row["step"] % cadence:
            continue
        item = observations.get((row["phase"], row["step"]))
        if item is None:
            continue
        side = before if row["step"] < injection else after
        if side is before and not injection - window <= row["step"] < injection:
            continue
        if side is after and not injection <= row["step"] <= injection + window:
            continue
        image = cv2.imread(str(episode / item["images"]["agentview"]))
        wrist_path = item["images"].get("wrist")
        wrist = cv2.imread(str(episode / wrist_path)) if wrist_path else None
        for label in row.get("atoms", []):
            atom = tuple(label["atom"])
            prediction = classifier.predict(image, atom, wrist)
            truth = bool(label["truth"])
            entry = dict(step=row["step"], truth=truth,
                         predicted=prediction["truth"] if prediction else None,
                         probability=prediction["confidence"] if prediction else None)
            side.setdefault(" ".join(atom), []).append(entry)
            confusion[(" ".join(atom), truth, entry["predicted"])] += 1
    atoms = sorted(set(before) | set(after))
    per_atom = {}
    for atom in atoms:
        pre, post = before.get(atom, []), after.get(atom, [])
        changed = bool(pre and post and all(r["truth"] for r in pre)
                       and any(not r["truth"] for r in post))
        per_atom[atom] = dict(
            changed=changed,
            pre_correct=f"{sum(r['predicted'] == r['truth'] for r in pre)}/{len(pre)}",
            post_correct=f"{sum(r['predicted'] == r['truth'] for r in post)}/{len(post)}",
            supported=all(r["predicted"] is not None for r in pre + post),
            pre=pre, post=post)
    values = list(per_atom.values())
    return dict(case=summary["case_id"], row=summary.get("init_row"),
                suite=summary.get("suite"), eligible=True, injection=injection,
                atoms=per_atom,
                changed_atoms=sum(value["changed"] for value in values),
                full_coverage=bool(values) and all(value["supported"] for value in values),
                all_samples_correct=bool(values) and all(
                    value["supported"]
                    and all(r["predicted"] == r["truth"] for r in value["pre"] + value["post"])
                    for value in values),
                confusion=[dict(atom=atom, truth=truth, predicted=predicted, count=count)
                           for (atom, truth, predicted), count in sorted(
                               confusion.items(),
                               key=lambda item: (item[0][0], item[0][1], str(item[0][2])))])


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--rows", type=int, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cadence", type=int, default=5)
    parser.add_argument("--window", type=int, default=15)
    args = parser.parse_args(argv)
    torch.set_num_threads(2)
    classifier = CameraAtomClassifier(args.checkpoint)
    scores = []
    for row in args.rows:
        for episode in sorted((args.data / str(row) / args.suite).glob("*/seed-*")):
            if (episode / "summary.json").exists():
                result = score_episode(episode, classifier, args.cadence, args.window)
                scores.append(result)
                print(result["case"], result.get("eligible"),
                      result.get("full_coverage"),
                      result.get("all_samples_correct"), flush=True)
    eligible = [item for item in scores if item.get("eligible")]
    correct = [item for item in eligible if item.get("all_samples_correct")]
    payload = dict(suite=args.suite, data=str(args.data),
                   checkpoint=str(args.checkpoint), rows=list(args.rows),
                   cadence=args.cadence, window=args.window,
                   episodes=len(scores), eligible=len(eligible),
                   all_samples_correct=len(correct),
                   full_coverage=sum(1 for item in eligible if item.get("full_coverage")),
                   strict_rate=(len(correct) / len(eligible)) if eligible else None,
                   scores=scores)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2))
    print(json.dumps({key: payload[key] for key in
                      ("suite", "episodes", "eligible", "all_samples_correct",
                       "full_coverage", "strict_rate")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
