"""Train per-goal-atom camera heads across LIBERO suites.

Suite-generic version of ``train_l10_atoms.py`` (see
reports/2026-12-11-l10-training-porting-guide.md).  Differences from the L10
script:

* episodes are discovered from any number of ``--data`` roots with an explicit
  per-suite row split (no ``4*/l10`` glob and no hard-coded row numbers);
* ROI candidates are derived from the simulator boxes for the receiving
  region (with suffix qualifiers such as ``top``/``middle``/``front``), with
  the moved object as fallback, and existing base heads keep their frozen ROI;
* atoms shared by several suites (e.g. ``on akita_black_bowl_1 plate_1`` in
  goal and spatial) automatically share one training pool.

Outputs (same contract as the L10 script): ``camera_atoms.pt``,
``results.json``, ``coverage.json`` and an optional ``heldout_results.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np
import torch

from edge_perception.camera_atoms import CameraNet, patch

ROI_QUALIFIERS = ("top", "middle", "bottom", "front", "back", "side",
                  "cook", "heating", "contain", "left", "right")


def atom_seed(atom, attempt: int) -> int:
    """Deterministic per-atom seed so a retrain reproduces the same head."""

    digest = hashlib.md5(" ".join(atom).encode()).hexdigest()
    return 2210 + int(digest[:8], 16) % 100000 + 7919 * attempt


def atom_in_shard(atom, shard: int, shards: int) -> bool:
    digest = hashlib.md5(" ".join(atom).encode()).hexdigest()
    return int(digest[:8], 16) % max(1, shards) == shard % max(1, shards)


def rows(path):
    with path.open() as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def parse_suite_rows(values: list[str]) -> dict[str, set[int]]:
    mapping: dict[str, set[int]] = defaultdict(set)
    for chunk in values:
        for part in filter(None, chunk.split(";")):
            suite, numbers = part.split("=", 1)
            mapping[suite.strip()].update(int(value) for value in numbers.split(","))
    return dict(mapping)


def episodes(roots):
    for root in roots:
        for summary in sorted(root.glob("*/*/*/seed-*/summary.json")):
            try:
                info = json.loads(summary.read_text())
            except json.JSONDecodeError:
                continue
            yield summary.parent, info


def box_for(atom, boxes, width, height):
    """Box for the receiving region of ``atom`` and whether it was resolved.

    When the region/appliance cannot be matched to a simulator body (e.g.
    ``main_table_stove_front_region``), the moved object is used as a coarse
    fallback and the caller enlarges the crop/uses 128 px so the relation keeps
    its spatial context instead of showing only the object.
    """

    if len(atom) < 2 or not boxes:
        return None, False
    token = str(atom[-1])
    candidates: list[str] = []
    base = token.split("_1")[0]
    if base != token:
        candidates.append(base + "_1")
    name = token[:-7] if token.endswith("_region") else token
    parts = name.split("_")
    for count in range(len(parts), 1, -1):
        candidates.append("_".join(parts[:count]))
    qualifiers = [word for word in token.split("_") if word in ROI_QUALIFIERS]
    for candidate in candidates:
        matched = [value for key, value in boxes.items() if key.startswith(candidate)]
        if not matched:
            continue
        if qualifiers:
            preferred = [
                value for key, value in boxes.items()
                if key.startswith(candidate)
                and any(word in key.split("_") for word in qualifiers)
            ]
            matched = preferred or matched
        matched = np.asarray(matched, dtype=np.float64)
        return [
            float(matched[:, 0].min() / width),
            float(matched[:, 1].min() / height),
            float(matched[:, 2].max() / width),
            float(matched[:, 3].max() / height),
        ], True
    if len(atom) >= 2:
        matched = [value for key, value in boxes.items() if key.startswith(str(atom[1]))]
        if matched:
            matched = np.asarray(matched, dtype=np.float64)
            return [
                float(matched[:, 0].min() / width),
                float(matched[:, 1].min() / height),
                float(matched[:, 2].max() / width),
                float(matched[:, 3].max() / height),
            ], False
    return None, False


def object_box(atom, boxes, width, height):
    if len(atom) < 2 or not boxes:
        return None
    matched = [value for key, value in boxes.items() if key.startswith(str(atom[1]))]
    if not matched:
        return None
    matched = np.asarray(matched, dtype=np.float64)
    return [
        float(matched[:, 0].min() / width),
        float(matched[:, 1].min() / height),
        float(matched[:, 2].max() / width),
        float(matched[:, 3].max() / height),
    ]


def collect(roots, train_rows, dev_rows, test_rows):
    data = defaultdict(list)
    episode_stats = []
    for episode, info in episodes(roots):
        if info.get("status") not in (None, "ok"):
            continue
        suite = str(info.get("suite") or "")
        row = int(info.get("init_row", -1))
        if row in train_rows.get(suite, set()):
            split = "train"
        elif row in dev_rows.get(suite, set()):
            split = "dev"
        elif row in test_rows.get(suite, set()):
            split = "test"
        else:
            continue
        ground_truth = episode / "ground_truth.jsonl"
        observation_path = episode / "observations.jsonl"
        if not ground_truth.exists() or not observation_path.exists():
            continue
        header = None
        for item in rows(ground_truth):
            header = item
            break
        if header is None:
            continue
        width = float((header.get("image") or {}).get("width") or 256)
        height = float((header.get("image") or {}).get("height") or 256)
        observations = {(item["phase"], item["step"]): item
                        for item in rows(observation_path)
                        if item.get("event") == "step"
                        and item.get("images", {}).get("agentview")}
        counts = Counter()
        group = f"{suite}/{info['case_id']}/row{row}"
        for item in rows(ground_truth):
            if item.get("event") != "step":
                continue
            key = (item["phase"], item["step"])
            observation = observations.get(key)
            if observation is None:
                continue
            step = int(item["step"])
            injection = info.get("injection_step")
            near_injection = injection is not None and abs(step - injection) <= 15
            image = episode / observation["images"]["agentview"]
            wrist_path = (episode / observation["images"]["wrist"]
                          if observation["images"].get("wrist") else None)
            boxes = item.get("boxes") or {}
            for label in item.get("atoms", []):
                atom = tuple(label["atom"])
                truth = int(label["truth"])
                counts[(atom, truth)] += 1
                stride = 2 if truth else 8
                if not near_injection and step % stride:
                    continue
                box, anchor_resolved = box_for(atom, boxes, width, height)
                data[atom].append(dict(path=image, truth=truth, split=split,
                                       wrist_path=wrist_path, group=group,
                                       suite=suite, box=box,
                                       anchor_resolved=anchor_resolved,
                                       target_box=object_box(atom, boxes, width, height)))
        episode_stats.append(dict(case=info["case_id"], suite=suite, row=row,
                                  split=split, success=info.get("success_ever"),
                                  atoms={" ".join(atom): {
                                      "negative": counts[(atom, 0)],
                                      "positive": counts[(atom, 1)]}
                                      for atom, _ in counts}))
    return data, episode_stats


def region_for(samples):
    anchor = [row["box"] for row in samples
              if row["split"] == "train" and row.get("anchor_resolved")
              and row["box"] is not None]
    margin = 0.12
    if len(anchor) < 8:
        anchor = [row["target_box"] for row in samples
                  if row["split"] == "train" and row["target_box"] is not None]
        margin = 0.18
    if not anchor:
        return [0.0, 0.0, 1.0, 1.0]
    boxes = np.asarray(anchor)
    lo = np.percentile(boxes[:, :2], 10, axis=0) - margin
    hi = np.percentile(boxes[:, 2:], 90, axis=0) + margin
    region = np.clip(np.r_[lo, hi], 0, 1)
    if min(region[2:] - region[:2]) < 0.08:
        return [0.0, 0.0, 1.0, 1.0]
    return region.tolist()


def union_region(samples):
    """Union of the receiving region and the moved object over training frames.

    The basket-only crop cannot separate "object in the basket" from "empty
    basket with the gripper still above it": the released object is often fully
    occluded by the gripper in the positive frames.  Including the object's
    training positions shows it lying elsewhere when the relation is false.
    """

    boxes = []
    for row in samples:
        if row["split"] != "train":
            continue
        for key in ("box", "target_box"):
            if row[key] is not None:
                boxes.append(row[key])
    if not boxes:
        return [0.0, 0.0, 1.0, 1.0]
    boxes = np.asarray(boxes)
    lo = np.percentile(boxes[:, :2], 5, axis=0) - 0.05
    hi = np.percentile(boxes[:, 2:], 95, axis=0) + 0.05
    region = np.clip(np.r_[lo, hi], 0, 1)
    if min(region[2:] - region[:2]) < 0.08:
        return [0.0, 0.0, 1.0, 1.0]
    return region.tolist()


def predict(net, images):
    if not len(images):
        return np.empty(0)
    with torch.inference_mode():
        return np.concatenate([
            net(torch.from_numpy(chunk).permute(0, 3, 1, 2).float().div(255))
            .sigmoid().numpy()
            for chunk in np.array_split(images, max(1, (len(images) + 127) // 128))
        ])


def metrics(labels, probabilities, threshold):
    if not len(labels):
        return None
    pred = probabilities >= threshold
    tn = int(np.sum((labels == 0) & ~pred))
    fp = int(np.sum((labels == 0) & pred))
    fn = int(np.sum((labels == 1) & ~pred))
    tp = int(np.sum((labels == 1) & pred))
    return dict(n=len(labels), positive=int(sum(labels)), tn=tn, fp=fp, fn=fn, tp=tp,
                accuracy=float((tn + tp) / len(labels)),
                balanced_accuracy=float((tn / (tn + fp) + tp / (tp + fn)) / 2)
                if len(set(labels)) == 2 else None)


def per_suite_metrics(labels, probabilities, threshold, suites):
    """Balanced accuracy per suite, for suites whose dev split has both labels."""

    result = {}
    for suite in sorted(set(str(value) for value in suites)):
        mask = suites == suite
        score = metrics(labels[mask], probabilities[mask], threshold)
        if score is not None and score.get("balanced_accuracy") is not None:
            result[suite] = score
    return result


def worst_suite_score(per_suite) -> float:
    """Model-selection objective: do not buy one suite by regressing another."""

    if not per_suite:
        return 0.0
    return min(value["balanced_accuracy"] for value in per_suite.values())


def fit(net, images, labels, groups, epochs, learning_rate):
    device = torch.device("cuda")
    net = net.to(device)
    x = torch.from_numpy(images).permute(0, 3, 1, 2).to(device)
    y = torch.tensor(labels, dtype=torch.float32, device=device)
    counts = Counter(zip(groups, labels))
    class_groups = Counter(label for _, label in counts)
    weights = torch.tensor([1 / (counts[(group, label)] * class_groups[label])
                            for group, label in zip(groups, labels)], device=device)
    optimizer = torch.optim.AdamW(net.parameters(), lr=learning_rate, weight_decay=0.001)
    for _ in range(epochs):
        for indices in torch.multinomial(
            weights, 32 * max(18, min(55, len(y) // 32)), replacement=True
        ).split(32):
            batch = x[indices].float().div(255)
            affine = torch.eye(2, 3, device=device).repeat(len(indices), 1, 1)
            affine[:, :, 2].uniform_(-0.075, 0.075)
            zoom = torch.empty(len(indices), device=device).uniform_(0.93, 1.07)
            affine[:, 0, 0] = affine[:, 1, 1] = zoom
            grid = torch.nn.functional.affine_grid(affine, batch.shape, align_corners=False)
            batch = torch.nn.functional.grid_sample(batch, grid, padding_mode="border",
                                                    align_corners=False)
            gain = torch.empty(len(indices), 1, 1, 1, device=device).uniform_(0.9, 1.1)
            logits = net((batch * gain).clamp(0, 1))
            loss = torch.nn.functional.binary_cross_entropy_with_logits(logits, y[indices])
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
    return net.cpu().eval()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, action="append", required=True)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=22)
    parser.add_argument("--train-rows", action="append", default=[],
                        help="suite=rows, e.g. 'goal=40,41,42;object=40,41,42'")
    parser.add_argument("--dev-rows", action="append", default=[])
    parser.add_argument("--test-rows", action="append", default=[])
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--evaluate-checkpoint", type=Path)
    parser.add_argument("--refine-atom", action="append", default=[],
                        help="retrain only these atoms at 128px with the full ROI")
    parser.add_argument("--size", type=int, default=64)
    parser.add_argument("--seeds", type=int, default=2,
                        help="train up to N seeded candidates per atom")
    parser.add_argument("--retry-below", type=float, default=0.97,
                        help="train another seed when the worst-suite dev BA is below this")
    parser.add_argument("--atom-shard", type=int, default=0,
                        help="only train atoms whose hash falls in this shard")
    parser.add_argument("--atom-shards", type=int, default=1)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(2210)
    torch.set_num_threads(2)

    train_rows = parse_suite_rows(args.train_rows)
    dev_rows = parse_suite_rows(args.dev_rows)
    test_rows = parse_suite_rows(args.test_rows)
    if not train_rows or not dev_rows:
        raise SystemExit("--train-rows and --dev-rows are required")
    data, episodes_seen = collect(args.data, train_rows, dev_rows, test_rows)
    base = {}
    if args.base is not None:
        base = {tuple(item["atom"]): item for item in
                torch.load(args.base, map_location="cpu", weights_only=True)["atoms"]}

    coverage = []
    for atom, samples in sorted(data.items()):
        counts = {part: Counter(row["truth"] for row in samples if row["split"] == part)
                  for part in ("train", "dev", "test")}
        coverage.append(dict(atom=list(atom), existing=atom in base,
                             counts={part: dict(count) for part, count in counts.items()}))
    (args.output / "coverage.json").write_text(json.dumps(
        dict(episodes=episodes_seen, atoms=coverage), indent=2))
    if args.audit_only:
        print(json.dumps(coverage, indent=2))
        return 0

    if args.evaluate_checkpoint:
        checkpoint = {tuple(item["atom"]): item for item in torch.load(
            args.evaluate_checkpoint, map_location="cpu", weights_only=True)["atoms"]}
        scores = []
        for atom, samples in sorted(data.items()):
            test = [row for row in samples if row["split"] == "test"]
            entry = checkpoint.get(atom)
            if not test or entry is None:
                scores.append(dict(atom=list(atom), supported=entry is not None,
                                   test_samples=len(test), score=None))
                continue
            images, labels = [], []
            for row in test:
                image = cv2.imread(str(row["path"]))
                if image is None:
                    continue
                size = entry.get("size", 64)
                parts = [patch(image, entry["region"], size)]
                if "wrist" in entry.get("views", ("agentview",)):
                    wrist = cv2.imread(str(row["wrist_path"])) if row["wrist_path"] else None
                    if wrist is None:
                        continue
                    parts.append(patch(wrist, (0, 0, 1, 1), size))
                images.append(np.concatenate(parts, axis=2))
                labels.append(row["truth"])
            net = CameraNet(input_channels=3 * len(entry.get("views", ("agentview",)))).eval()
            net.load_state_dict(entry["weights"])
            result = metrics(np.asarray(labels), predict(net, np.asarray(images)),
                             entry["threshold"])
            scores.append(dict(atom=list(atom), supported=True, test_samples=len(test),
                               score=result))
            print(" ".join(atom), result, flush=True)
        (args.output / "heldout_results.json").write_text(json.dumps(scores, indent=2))
        return 0

    models = dict(base)
    results = []
    requested = {tuple(value.split()) for value in args.refine_atom}
    for atom, samples in sorted(data.items()):
        if requested and atom not in requested:
            continue
        if not atom_in_shard(atom, args.atom_shard, args.atom_shards):
            continue
        if not all({0, 1}.issubset({row["truth"] for row in samples
                                    if row["split"] == part})
                   for part in ("train", "dev")):
            results.append(dict(atom=list(atom),
                                status="insufficient_train_or_dev_labels",
                                counts={part: dict(Counter(
                                    row["truth"] for row in samples if row["split"] == part))
                                    for part in ("train", "dev", "test")}))
            continue
        refine = atom in requested
        specs = []
        if atom in base and not refine:
            specs.append(("base", base[atom]["region"],
                          int(base[atom].get("size", 64))))
        if refine or len(atom) >= 3:
            specs.append(("union", union_region(samples), 128))
        if not specs:
            specs.append(("anchor", region_for(samples), int(args.size)))

        def load(region, size):
            images, labels, splits, groups, suites = [], [], [], [], []
            for row in samples:
                image = cv2.imread(str(row["path"]))
                if image is None:
                    continue
                images.append(patch(image, region, size))
                labels.append(row["truth"])
                splits.append(row["split"])
                groups.append(row["group"])
                suites.append(row["suite"])
            return tuple(np.asarray(value)
                         for value in (images, labels, splits, groups, suites))

        thresholds = np.arange(0.1, 0.901, 0.05)
        all_candidates = []
        for region_name, region, size in specs:
            images, labels, splits, groups, suites = load(region, size)
            if not len(images):
                continue
            train, dev, test = (splits == part for part in ("train", "dev", "test"))

            def select(probs):
                best = None
                for value in thresholds:
                    per = per_suite_metrics(labels[dev], probs, value, suites[dev])
                    key = (worst_suite_score(per), -abs(float(value) - 0.5))
                    if best is None or key > best[0]:
                        best = (key, float(value), per)
                return best[1], best[2]

            candidates = []
            if region_name == "base" and atom in base:
                net_base = CameraNet(input_channels=3)
                net_base.load_state_dict(base[atom]["weights"])
                probs = predict(net_base.eval(), images[dev])
                threshold = float(base[atom]["threshold"])
                per = per_suite_metrics(labels[dev], probs, threshold, suites[dev])
                candidates.append(dict(
                    net=net_base, source="retained_base", threshold=threshold,
                    dev_probs=probs, dev_by_suite=per, region=region, size=size,
                    region_name=region_name, dev_labels=labels[dev],
                    test_probs=predict(net_base, images[test]),
                    test_labels=labels[test], test_suites=suites[test],
                    train=dict(n=int(train.sum()), positive=int(labels[train].sum())),
                    score=(worst_suite_score(per),
                           metrics(labels[dev], probs, threshold)["accuracy"])))
            for attempt in range(1, max(1, int(args.seeds)) + 1):
                torch.manual_seed(atom_seed(atom, attempt))
                net = CameraNet(input_channels=3)
                warm = atom in base and region_name == "base"
                if warm:
                    net.load_state_dict(base[atom]["weights"])
                net = fit(net, images[train], labels[train], groups[train], args.epochs,
                          0.00045 if warm else 0.001)
                dev_probs = predict(net, images[dev])
                threshold, per = select(dev_probs)
                overall = metrics(labels[dev], dev_probs, threshold)["accuracy"]
                candidates.append(dict(
                    net=net, source=("finetuned" if warm else "new"),
                    threshold=threshold, dev_probs=dev_probs, dev_by_suite=per,
                    region=region, size=size, region_name=region_name,
                    dev_labels=labels[dev],
                    test_probs=predict(net, images[test]),
                    test_labels=labels[test], test_suites=suites[test],
                    train=dict(n=int(train.sum()), positive=int(labels[train].sum())),
                    score=(worst_suite_score(per), overall)))
                if candidates[-1]["score"][0] >= args.retry_below:
                    break
            all_candidates.append(max(candidates, key=lambda item: item["score"]))
        if not all_candidates:
            results.append(dict(atom=list(atom), status="no_readable_images"))
            continue
        chosen = max(all_candidates, key=lambda item: item["score"])
        net = chosen["net"]
        threshold = chosen["threshold"]
        region = chosen["region"]
        size = chosen["size"]
        dev_probs = chosen["dev_probs"]
        dev_by_suite = chosen["dev_by_suite"]
        test_probs = chosen["test_probs"]
        test_score = metrics(chosen["test_labels"], test_probs, threshold)
        models[atom] = dict(atom=list(atom), weights=net.state_dict(), region=region,
                            threshold=float(threshold), size=size,
                            views=["agentview"])
        result = dict(atom=list(atom), status="trained", source=chosen["source"],
                      roi_source=chosen["region_name"], size=size,
                      threshold=float(threshold), roi=region,
                      dev=metrics(chosen["dev_labels"], dev_probs, threshold),
                      dev_by_suite=dev_by_suite,
                      test=test_score,
                      test_by_suite=per_suite_metrics(chosen["test_labels"], test_probs,
                                                      threshold, chosen["test_suites"]),
                      train=chosen["train"])
        results.append(result)
        print(" ".join(atom), chosen["region_name"], result["dev"], test_score, flush=True)
    torch.save({"atoms": list(models.values())}, args.output / "camera_atoms.pt")
    (args.output / "results.json").write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
