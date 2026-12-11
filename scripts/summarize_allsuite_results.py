"""Aggregate relation training, offline detection and online recovery results.

Reads the artifacts produced by ``train_suite_atoms.py``,
``score_suite_detection.py`` and ``run_allsuite_online.py`` and emits the
per-suite tables used in the report.  Nothing here runs the simulator: it only
parses summary.json / reanchor.jsonl / ground-truth logs.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def rows(path):
    with Path(path).open() as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def episodes(root: Path, suite: str, rows_wanted):
    for row in rows_wanted:
        for episode in sorted((root / str(row) / suite).glob("*/seed-*")):
            summary = episode / "summary.json"
            if summary.exists():
                yield row, episode, json.loads(summary.read_text())


def detection_summary(path: Path) -> dict:
    payload = json.loads(path.read_text())
    eligible = [item for item in payload["scores"] if item.get("eligible")]
    correct = [item for item in eligible if item.get("all_samples_correct")]
    per_atom = defaultdict(lambda: [0, 0])
    for item in eligible:
        for atom, value in item.get("atoms", {}).items():
            per_atom[atom][1] += 1
            if value.get("supported") and all(
                entry["predicted"] == entry["truth"]
                for entry in value["pre"] + value["post"]
            ):
                per_atom[atom][0] += 1
    return dict(episodes=payload.get("episodes"), eligible=len(eligible),
                all_samples_correct=len(correct),
                strict_rate=(len(correct) / len(eligible)) if eligible else None,
                rows=payload.get("rows"),
                per_atom={atom: f"{correct_count}/{total}"
                          for atom, (correct_count, total) in sorted(per_atom.items())})


def online_episode(episode: Path, summary: dict) -> dict:
    events = list(rows(episode / "reanchor.jsonl")) if (
        episode / "reanchor.jsonl").exists() else []
    injection = summary.get("injection_step")
    goal_atoms = [" ".join(atom) for atom in summary.get("goal_atoms") or []]
    revoked = [goal_atoms[index] for index in summary.get("revoked_goal_indices") or []
               if index < len(goal_atoms)]
    alarms = [event for event in events if event["event"] == "suspected_rollback"]
    early = [event for event in alarms
             if injection is not None and event.get("step", 0) <= injection]
    selected = [event for event in events if event["event"] == "selected"]
    fallback = [event for event in events if event["event"] == "selection_fallback"]
    armed = [event for event in events if event["event"] == "goal_monitor_armed"]
    first_alarm = next((event for event in alarms
                        if injection is not None and event.get("step", 0) > injection), None)
    losses = set(first_alarm.get("losses") or []) if first_alarm else set()
    matched = bool(first_alarm) and set(revoked) <= losses and losses <= set(revoked)
    return dict(
        case=summary.get("case_id"), row=summary.get("init_row"),
        status=summary.get("status"), steps=summary.get("steps"),
        injection=injection, valid=bool(summary.get("case_valid")),
        success_ever=summary.get("success_ever"),
        recovered=summary.get("recovered"), termination=summary.get("termination"),
        revoked=revoked,
        armed_step=(armed[0].get("step") if armed else None),
        first_alarm=(first_alarm.get("step") if first_alarm else None),
        alarm_latency=(first_alarm.get("step") - injection
                       if first_alarm and injection is not None else None),
        alarm_matched=matched,
        early_alarm=bool(early),
        selected=(selected[0].get("candidate") if selected else None),
        selected_source=(selected[0].get("source") if selected else None),
        fallback=(fallback[0].get("candidate") if fallback else None),
    )


def online_summary(root: Path, suites, rows_wanted) -> dict:
    result = {}
    for suite in suites:
        entries = []
        for row, episode, summary in episodes(root, suite, rows_wanted):
            entries.append(online_episode(episode, summary))
        valid = [item for item in entries if item["valid"] and item["injection"] is not None]
        result[suite] = dict(
            episodes=len(entries), valid=len(valid),
            success_ever=sum(1 for item in entries if item["success_ever"]),
            alarm_matched=sum(1 for item in valid if item["alarm_matched"]),
            early_alarm=sum(1 for item in valid if item["early_alarm"]),
            recovered=sum(1 for item in valid if item["recovered"]),
            local_anchor=sum(1 for item in valid
                             if item["selected"] and item["selected"] != "Start"),
            fallback=sum(1 for item in valid if item["fallback"] == "Start"),
            entries=entries,
        )
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-dir", type=Path)
    parser.add_argument("--scores", action="append", default=[],
                        help="suite=path/to/score.json")
    parser.add_argument("--online", action="append", default=[],
                        help="tag=path/to/run_root")
    parser.add_argument("--online-rows", default="47")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    rows_wanted = [int(value) for value in args.online_rows.split(",") if value]
    suites = ["goal", "object", "spatial", "l10"]

    payload: dict = {}
    if args.train_dir is not None:
        results = json.loads((args.train_dir / "results.json").read_text())
        coverage = {}
        if (args.train_dir / "coverage.json").exists():
            coverage = json.loads((args.train_dir / "coverage.json").read_text())
        atom_status = Counter(item.get("status") for item in results)
        payload["train"] = dict(
            episodes=len(coverage.get("episodes") or []),
            atoms=len(coverage.get("atoms") or results),
            status=dict(atom_status),
            results=results,
        )
    if args.scores:
        payload["detection"] = {}
        for item in args.scores:
            suite, path = item.split("=", 1)
            payload["detection"][suite] = detection_summary(Path(path))
    if args.online:
        payload["online"] = {}
        for item in args.online:
            tag, path = item.split("=", 1)
            payload["online"][tag] = online_summary(Path(path), suites, rows_wanted)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2))
    compact = {}
    for key, data in payload.items():
        if key == "train":
            compact[key] = {name: value for name, value in data.items()
                            if name != "results"}
        else:
            compact[key] = {name: {field: value for field, value in data[name].items()
                                   if field != "entries"}
                            for name in data}
    print(json.dumps(compact, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
