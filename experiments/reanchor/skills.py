"""Registered recovery skills and their observable entry/exit conditions."""

from dataclasses import dataclass


@dataclass(frozen=True)
class OpenContainer:
    kind: str

    def observed(self, target, observation):
        return next(
            (
                c
                for c in observation["containers"]
                if c["target"] == target and c["kind"] == self.kind
            ),
            None,
        )

    def can_start(self, target, relation, observation):
        item = self.observed(target, observation)
        return (
            item is not None
            and item["open"] is False
            and relation in item["required_for"]
            and observation["empty_gripper"] is True
        )

    def verified(self, target, observation):
        item = self.observed(target, observation)
        return item["open"] if item is not None else None

    def instruction(self, target):
        return "open " + target


SKILLS = {"open_drawer": OpenContainer("drawer"), "open_door": OpenContainer("door")}
