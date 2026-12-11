"""Map learned relation predictions to BDDL goal-atom truth.

Recovery currently asks the simulator ``problem._eval_predicate``.  This adapter
turns the edge relation model's per-frame predictions into the same atom truth
vector, so a recovery loop can consume perception instead of the simulator.
Atoms without a learned signal (open/close/turnon) are marked unsupported and
must fall back to the simulator or stay unknown.
"""

from __future__ import annotations

from typing import Any


def pair_state(pair: dict[str, Any]) -> bool:
    if "state" in pair:
        return pair["state"] == "true"
    return float(pair.get("probability", 0.0)) >= 0.5


class PerceptionGoalTruth:
    def __init__(self, goal_atoms: list[list[Any]], classes: list[str] | None = None) -> None:
        self.goal_atoms = [list(atom) for atom in goal_atoms]
        self.classes = classes or []

    def _type_of(self, instance: str) -> str | None:
        for name in self.classes:
            if instance == name or instance.startswith(name + "_"):
                return name
        for name in self.classes:
            if name in instance:
                return name
        return None

    def map(self, predicates: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        pairs = predicates.get("_pairs") or []
        result: list[dict[str, Any]] = []
        for atom in self.goal_atoms:
            predicate = str(atom[0]).lower()
            if predicate == "turnon":
                item = predicates.get("turnon", {})
                result.append(
                    {
                        "atom": atom,
                        "truth": item.get("state") == "true",
                        "confidence": float(item.get("confidence", 0.0)),
                        "supported": True,
                    }
                )
                continue
            if predicate in {"open", "close"}:
                item = predicates.get("open" if predicate == "open" else "closed", {})
                truth = item.get("state") == "true"
                result.append(
                    {
                        "atom": atom,
                        "truth": truth,
                        "confidence": float(item.get("confidence", 0.0)),
                        "supported": True,
                    }
                )
                continue
            if predicate in {"on", "in"}:
                obj_type = self._type_of(str(atom[1])) if len(atom) >= 3 else None
                fix_type = self._type_of(str(atom[2])) if len(atom) >= 3 else None
                matching = [
                    pair
                    for pair in pairs
                    if pair.get("predicate") == predicate
                    and (obj_type is None or pair.get("object") == obj_type)
                    and (fix_type is None or pair.get("fixture") == fix_type)
                ]
                if matching:
                    best = max(matching, key=lambda pair: pair.get("probability", 0.0))
                    truth = pair_state(best)
                    confidence = float(best.get("probability", 0.0))
                else:
                    item = predicates.get(predicate, {})
                    truth = item.get("state") == "true"
                    confidence = float(item.get("confidence", 0.0))
                result.append(
                    {
                        "atom": atom,
                        "truth": truth,
                        "confidence": confidence,
                        "supported": True,
                    }
                )
            else:
                result.append(
                    {
                        "atom": atom,
                        "truth": None,
                        "confidence": 0.0,
                        "supported": False,
                    }
                )
        return result

    def supported(self) -> bool:
        return all(
            str(atom[0]).lower() in {"on", "in"} for atom in self.goal_atoms
        )
