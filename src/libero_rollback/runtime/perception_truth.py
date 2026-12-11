"""Load precomputed perception goal-atom truth and override the injector truth.

The file is produced by ``scripts/predict_goal_truth.py`` (``rows`` with
``phase``/``step``/``atoms``).  Truth entries that are unsupported or ``None``
fall back to the simulator predicate, so recovery always has a defined value.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any


class PerceptionTruth:
    def __init__(self, path: str | Path, confirm_steps: int = 3) -> None:
        self.confirm_steps = max(1, int(confirm_steps))
        self.counts: list[int] = []
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = payload.get("rows", payload)
        self.rows: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for row in rows:
            key = (str(row.get("phase")), int(row.get("step", 0)))
            self.rows[key] = list(row.get("atoms") or [])
        self.context: tuple[str, int] = ("", 0)

    def set_context(self, phase: str, step: int) -> None:
        self.context = (str(phase), int(step))

    def goal_truth(self, fallback: Callable[[], list[bool]]) -> list[bool]:
        row = self.rows.get(self.context)
        if not row:
            return fallback()
        current = list(fallback())
        result: list[bool] = []
        while len(self.counts) < len(current):
            self.counts.append(0)
        for index, item in enumerate(row):
            if index >= len(current):
                break
            truth = item.get("truth")
            if item.get("supported") and truth is not None:
                if truth:
                    self.counts[index] += 1
                else:
                    self.counts[index] = 0
                result.append(self.counts[index] >= self.confirm_steps)
            else:
                result.append(bool(current[index]))
        return result
