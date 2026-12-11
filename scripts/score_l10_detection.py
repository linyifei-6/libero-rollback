"""Score camera atom decisions around valid L10 L0 injections."""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
import torch

from edge_perception.camera_atoms import CameraAtomClassifier


def rows(path):
    with path.open() as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def score_episode(episode, classifier):
    summary = json.loads((episode / "summary.json").read_text())
    injection = summary.get("injection_step")
    if injection is None or not summary.get("case_valid"):
        return dict(case=summary["case_id"], row=summary["init_row"], eligible=False)
    obs = {(row["phase"], row["step"]): row for row in rows(episode / "observations.jsonl")
           if row.get("event") == "step" and row.get("images", {}).get("agentview")}
    before, after = {}, {}
    atom_confusion = Counter()
    for row in rows(episode / "ground_truth.jsonl"):
        if row.get("event") != "step" or row["step"] % 5:
            continue
        item = obs.get((row["phase"], row["step"]))
        if item is None:
            continue
        side = before if row["step"] < injection else after
        if side is before and not injection - 15 <= row["step"] < injection:
            continue
        if side is after and not injection <= row["step"] <= injection + 15:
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
            atom_confusion[(" ".join(atom), truth, entry["predicted"])] += 1
    atoms = sorted(set(before) | set(after))
    per_atom = {}
    for atom in atoms:
        pre, post = before.get(atom, []), after.get(atom, [])
        changed = bool(pre and post and all(r["truth"] for r in pre)
                       and any(not r["truth"] for r in post))
        pre_correct = sum(r["predicted"] == r["truth"] for r in pre)
        post_correct = sum(r["predicted"] == r["truth"] for r in post)
        per_atom[atom] = dict(changed=changed, pre_correct=f"{pre_correct}/{len(pre)}",
                              post_correct=f"{post_correct}/{len(post)}",
                              supported=all(r["predicted"] is not None for r in pre + post),
                              pre=pre, post=post)
    all_atoms = list(per_atom.values())
    return dict(case=summary["case_id"], row=summary["init_row"], eligible=True,
                injection=injection, atoms=per_atom,
                changed_atoms=sum(v["changed"] for v in all_atoms),
                full_coverage=bool(all_atoms) and all(v["supported"] for v in all_atoms),
                all_samples_correct=bool(all_atoms) and all(
                    v["supported"] and all(r["predicted"] == r["truth"]
                                           for r in v["pre"] + v["post"])
                    for v in all_atoms),
                confusion=[dict(atom=atom, truth=truth, predicted=predicted, count=count)
                           for (atom, truth, predicted), count in sorted(atom_confusion.items(),
                           key=lambda item: (item[0][0], item[0][1], str(item[0][2])))])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("runs/2026-12-11-l10-coverage"))
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--rows", type=int, nargs="+", default=[40])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(2)
    classifier = CameraAtomClassifier(args.checkpoint)
    scores = []
    for row in args.rows:
        for episode in sorted((args.data / str(row) / "l10").glob("*/seed-*")):
            if (episode / "summary.json").exists():
                result = score_episode(episode, classifier)
                scores.append(result)
                print(result["case"], result.get("full_coverage"),
                      result.get("all_samples_correct"), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(scores, indent=2))


if __name__ == "__main__":
    main()
