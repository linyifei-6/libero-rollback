"""Plot the all-suite relation/rollback summary (offline strict rate + online)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

matplotlib.rcParams["font.sans-serif"] = ["Noto Sans CJK JP", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

SUITES = ("goal", "object", "spatial", "l10")
LABELS = {"goal": "LIBERO-Goal", "object": "LIBERO-Object",
          "spatial": "LIBERO-Spatial", "l10": "LIBERO-10"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--title", default="2026-12-11 all-suite relation heads")
    args = parser.parse_args(argv)
    payload = json.loads(args.summary.read_text())
    detection = payload.get("detection") or {}
    online = payload.get("online") or {}

    figure, axes = plt.subplots(1, 2, figsize=(12.5, 4.2))
    ax = axes[0]
    rates = [100.0 * (detection.get(suite, {}).get("strict_rate") or 0.0) for suite in SUITES]
    counts = [f"{detection.get(suite, {}).get('all_samples_correct', 0)}/"
              f"{detection.get(suite, {}).get('eligible', 0)}" for suite in SUITES]
    bars = ax.bar([LABELS[suite] for suite in SUITES], rates,
                  color=["#4477aa", "#66aa55", "#cc9944", "#aa6677"])
    ax.axhline(80, color="#cc3333", linestyle="--", linewidth=1)
    ax.set_ylim(0, 108)
    ax.set_ylabel("strict injection-window accuracy (%)")
    ax.set_title("Offline: all sampled target atoms correct per episode")
    for bar, rate, count in zip(bars, rates, counts):
        ax.text(bar.get_x() + bar.get_width() / 2, rate + 2,
                f"{rate:.0f}%\n({count})", ha="center", va="bottom", fontsize=9)
    ax.tick_params(axis="x", rotation=12)

    ax = axes[1]
    variants = [name for name in ("camera", "control", "camera-grip") if name in online]
    width = 0.8 / max(1, len(variants))
    positions = range(len(SUITES))
    palettes = {"camera": "#4477aa", "control": "#999999", "camera-grip": "#66aa55"}
    for index, variant in enumerate(variants):
        values, labels = [], []
        for suite in SUITES:
            data = online[variant].get(suite, {})
            valid = max(1, data.get("valid", 0))
            values.append(100.0 * data.get("recovered", 0) / valid)
            labels.append(f"{data.get('recovered', 0)}/{data.get('valid', 0)}")
        offsets = [position + (index - (len(variants) - 1) / 2) * width
                   for position in positions]
        bars = ax.bar(offsets, values, width=width,
                      color=palettes.get(variant, "#777777"), label=variant)
        for bar, value, label in zip(bars, values, labels):
            ax.text(bar.get_x() + bar.get_width() / 2, value + 2, label,
                    ha="center", va="bottom", fontsize=8)
    ax.set_xticks(list(positions))
    ax.set_xticklabels([LABELS[suite] for suite in SUITES], rotation=12)
    ax.set_ylim(0, 108)
    ax.set_ylabel("recovered / valid injection (%)")
    ax.set_title("Online: final task recovery on the new layout")
    ax.legend(fontsize=8, loc="upper right")

    figure.suptitle(args.title, fontsize=12)
    figure.tight_layout()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.output, dpi=160)
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
