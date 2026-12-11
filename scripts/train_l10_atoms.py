"""Train L10 camera atom heads with disjoint layout rows and report held-out scores."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np
import torch

from edge_perception.camera_atoms import CameraNet, patch


def rows(path):
    with path.open() as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def episodes(root):
    for summary in sorted(root.glob("4*/l10/*/seed-*/summary.json")):
        info = json.loads(summary.read_text())
        yield summary.parent, info


def split_for(row, promoted_rows=()):
    return ("train" if row <= 42 or row == 45 or row in promoted_rows else
            "dev" if row in (43, 46) else "test")


def fixture_boxes(atom, boxes):
    fixture = ("plate_1" if atom[-1] == "living_room_table_plate_right_region"
               else atom[-1].split("_1")[0] + "_1")
    matched = [value for name, value in boxes.items() if name.startswith(fixture)]
    if not matched:
        return None
    matched = np.asarray(matched)
    return [matched[:, 0].min() / 256, matched[:, 1].min() / 256,
            matched[:, 2].max() / 256, matched[:, 3].max() / 256]


def target_boxes(atom, boxes):
    if len(atom) < 3:
        return None
    matched = [value for name, value in boxes.items() if name.startswith(atom[1])]
    if not matched:
        return None
    matched = np.asarray(matched)
    return [matched[:, 0].min() / 256, matched[:, 1].min() / 256,
            matched[:, 2].max() / 256, matched[:, 3].max() / 256]


def collect(roots, promoted_rows=()):
    data = defaultdict(list)
    episode_stats = []
    for episode, info in (entry for root in roots for entry in episodes(root)):
        split = split_for(info["init_row"], promoted_rows)
        observations = {(item["phase"], item["step"]): item
                        for item in rows(episode / "observations.jsonl")
                        if item.get("event") == "step" and item.get("images", {}).get("agentview")}
        counts = Counter()
        for item in rows(episode / "ground_truth.jsonl"):
            if item.get("event") != "step":
                continue
            key = (item["phase"], item["step"])
            observation = observations.get(key)
            if observation is None:
                continue
            step = item["step"]
            injection = info.get("injection_step")
            near_injection = injection is not None and abs(step - injection) <= 15
            image = episode / observation["images"]["agentview"]
            wrist_image = (episode / observation["images"]["wrist"]
                           if observation["images"].get("wrist") else None)
            for label in item.get("atoms", []):
                atom = tuple(label["atom"])
                truth = int(label["truth"])
                counts[(atom, truth)] += 1
                stride = 2 if truth else 8
                if not near_injection and step % stride:
                    continue
                data[atom].append(dict(path=image, truth=truth, split=split,
                                       wrist_path=wrist_image,
                                       group=f"{info['case_id']}/row{info['init_row']}",
                                       box=fixture_boxes(atom, item.get("boxes", {})),
                                       target_box=target_boxes(atom, item.get("boxes", {}))))
        episode_stats.append(dict(case=info["case_id"], row=info["init_row"],
                                  success=info["success_ever"], atoms={" ".join(atom):
                                  {"negative": counts[(atom, 0)], "positive": counts[(atom, 1)]}
                                  for atom, _ in counts}))
    return data, episode_stats


def region_for(samples, *, include_target=False):
    boxes = []
    for row in samples:
        if row["split"] != "train":
            continue
        if row["box"] is not None:
            boxes.append(row["box"])
        if include_target and row["target_box"] is not None:
            boxes.append(row["target_box"])
    boxes = np.asarray(boxes)
    if len(boxes) == 0:
        return [0., 0., 1., 1.]
    lo = np.percentile(boxes[:, :2], 10, axis=0) - .12
    hi = np.percentile(boxes[:, 2:], 90, axis=0) + .12
    region = np.clip(np.r_[lo, hi], 0, 1)
    if min(region[2:] - region[:2]) < .08:
        return [0., 0., 1., 1.]
    return region.tolist()


def predict(net, images):
    if not len(images):
        return np.empty(0)
    with torch.inference_mode():
        return np.concatenate([net(torch.from_numpy(chunk).permute(0, 3, 1, 2)
                                   .float().div(255)).sigmoid().numpy()
                               for chunk in np.array_split(images, max(1, (len(images) + 127) // 128))])


def metrics(labels, probabilities, threshold):
    if not len(labels):
        return None
    pred = probabilities >= threshold
    tn = int(np.sum((labels == 0) & ~pred))
    fp = int(np.sum((labels == 0) & pred))
    fn = int(np.sum((labels == 1) & ~pred))
    tp = int(np.sum((labels == 1) & pred))
    return dict(n=len(labels), positive=int(sum(labels)), tn=int(tn), fp=int(fp),
                fn=int(fn), tp=int(tp), accuracy=float((tn + tp) / len(labels)),
                balanced_accuracy=float((tn / (tn + fp) + tp / (tp + fn)) / 2)
                if len(set(labels)) == 2 else None)


def fit(net, images, labels, groups, epochs, learning_rate):
    device = torch.device("cuda")
    net = net.to(device)
    x = torch.from_numpy(images).permute(0, 3, 1, 2).to(device)
    y = torch.tensor(labels, dtype=torch.float32, device=device)
    counts = Counter(zip(groups, labels))
    class_groups = Counter(label for _, label in counts)
    weights = torch.tensor([1 / (counts[(group, label)] * class_groups[label])
                            for group, label in zip(groups, labels)], device=device)
    optimizer = torch.optim.AdamW(net.parameters(), lr=learning_rate, weight_decay=.001)
    for _ in range(epochs):
        for indices in torch.multinomial(weights, 32 * max(18, min(55, len(y) // 32)),
                                         replacement=True).split(32):
            batch = x[indices].float().div(255)
            affine = torch.eye(2, 3, device=device).repeat(len(indices), 1, 1)
            affine[:, :, 2].uniform_(-.075, .075)
            zoom = torch.empty(len(indices), device=device).uniform_(.93, 1.07)
            affine[:, 0, 0] = affine[:, 1, 1] = zoom
            grid = torch.nn.functional.affine_grid(affine, batch.shape, align_corners=False)
            batch = torch.nn.functional.grid_sample(batch, grid, padding_mode="border",
                                                    align_corners=False)
            gain = torch.empty(len(indices), 1, 1, 1, device=device).uniform_(.9, 1.1)
            logits = net((batch * gain).clamp(0, 1))
            loss = torch.nn.functional.binary_cross_entropy_with_logits(logits, y[indices])
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
    return net.cpu().eval()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("runs/2026-12-11-l10-coverage"))
    parser.add_argument("--extra-data", type=Path, action="append", default=[])
    parser.add_argument("--base", type=Path, default=Path("runs/2026-12-11-round1/single-dev-atoms.pt"))
    parser.add_argument("--output", type=Path, default=Path("runs/2026-12-11-l10-trained"))
    parser.add_argument("--epochs", type=int, default=22)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--evaluate-checkpoint", type=Path)
    parser.add_argument("--refine-cream", action="store_true",
                        help="retrain the cream-cheese basket head with a paired 128px crop")
    parser.add_argument("--refine-microwave", action="store_true",
                        help="retrain the microwave door head with a 128px crop")
    parser.add_argument("--refine-butter", action="store_true",
                        help="retrain the butter basket head with a paired 128px crop")
    parser.add_argument("--train-extra-row", type=int, action="append", default=[],
                        help="promote a previously evaluated layout into this run's training set")
    parser.add_argument("--refine-atom", action="append", default=[],
                        help="exact space-separated goal atom to retrain at 128px")
    parser.add_argument("--dual-atom", action="append", default=[],
                        help="exact goal atom to retrain with agent and wrist images")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(2210)
    torch.set_num_threads(2)
    data, episodes_seen = collect([args.data, *args.extra_data], set(args.train_extra_row))
    base = {tuple(item["atom"]): item for item in torch.load(args.base, map_location="cpu",
                                                       weights_only=True)["atoms"]}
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
        return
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
                if image is not None:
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
        return
    models = dict(base)
    results = []
    requested_atoms = {tuple(value.split()) for value in args.refine_atom}
    dual_atoms = {tuple(value.split()) for value in args.dual_atom}
    for atom, samples in sorted(data.items()):
        if requested_atoms and atom not in requested_atoms:
            continue
        if dual_atoms and atom not in dual_atoms:
            continue
        if args.refine_cream and atom != ("in", "cream_cheese_1", "basket_1_contain_region"):
            continue
        if args.refine_microwave and atom != ("close", "microwave_1"):
            continue
        if args.refine_butter and atom != ("in", "butter_1", "basket_1_contain_region"):
            continue
        if not all({0, 1}.issubset({row["truth"] for row in samples
                                   if row["split"] == part}) for part in ("train", "dev")):
            results.append(dict(atom=list(atom), status="insufficient_train_or_dev_labels"))
            continue
        dual = atom in dual_atoms
        refine = args.refine_cream or args.refine_microwave or args.refine_butter or bool(requested_atoms) or dual
        region = (region_for(samples, include_target=True) if args.refine_cream or args.refine_butter or requested_atoms or dual else
                  region_for(samples) if args.refine_microwave else
                  base[atom]["region"] if atom in base else region_for(samples))
        size = 128 if refine else 64
        images, labels, splits, groups = [], [], [], []
        for row in samples:
            image = cv2.imread(str(row["path"]))
            if image is None:
                continue
            parts = [patch(image, region, size)]
            if dual:
                wrist = cv2.imread(str(row["wrist_path"])) if row["wrist_path"] else None
                if wrist is None:
                    continue
                parts.append(patch(wrist, (0, 0, 1, 1), size))
            images.append(np.concatenate(parts, axis=2))
            labels.append(row["truth"])
            splits.append(row["split"])
            groups.append(row["group"])
        images, labels, splits, groups = map(np.asarray, (images, labels, splits, groups))
        train, dev, test = (splits == part for part in ("train", "dev", "test"))
        net = CameraNet(input_channels=6 if dual else 3)
        baseline = None
        if atom in base and not refine:
            net.load_state_dict(base[atom]["weights"])
            baseline = predict(net.eval(), images[dev])
        net = fit(net, images[train], labels[train], groups[train], args.epochs,
                  .00045 if atom in base and not refine else .001)
        dev_probs = predict(net, images[dev])
        thresholds = np.arange(.1, .901, .05)
        threshold = max(thresholds, key=lambda t: (metrics(labels[dev], dev_probs, t)["balanced_accuracy"],
                                                  -abs(t - .5)))
        source = "finetuned" if atom in base else "new"
        if baseline is not None:
            old_threshold = base[atom]["threshold"]
            old_score = metrics(labels[dev], baseline, old_threshold)["balanced_accuracy"]
            new_score = metrics(labels[dev], dev_probs, threshold)["balanced_accuracy"]
            if old_score >= new_score:
                net.load_state_dict(base[atom]["weights"])
                threshold = old_threshold
                dev_probs = baseline
                source = "retained_base"
        test_probs = predict(net, images[test])
        test_score = metrics(labels[test], test_probs, threshold)
        models[atom] = dict(atom=list(atom), weights=net.state_dict(), region=region,
                            threshold=float(threshold), size=size,
                            views=["agentview", "wrist"] if dual else ["agentview"])
        result = dict(atom=list(atom), status="trained", source=source, threshold=float(threshold),
                      roi=region, dev=metrics(labels[dev], dev_probs, threshold), test=test_score,
                      train=dict(n=int(train.sum()), positive=int(labels[train].sum()),
                                 groups=sorted(set(groups[train]))))
        results.append(result)
        print(" ".join(atom), result["dev"], test_score, flush=True)
    torch.save({"atoms": list(models.values())}, args.output / "camera_atoms.pt")
    (args.output / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
