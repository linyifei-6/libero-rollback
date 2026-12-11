"""Small reactive-sequence behavior tree for per-action recovery arbitration."""

from __future__ import annotations

from enum import Enum
from typing import Protocol


class Status(Enum):
    SUCCESS = "success"
    RUNNING = "running"
    FAILURE = "failure"


class TickContext(Protocol):
    action: list[float] | None


class Node(Protocol):
    name: str

    def tick(self, context: TickContext) -> Status: ...


class ReactiveSequence:
    """Recheck guards on every action, then run the first active action branch."""

    def __init__(self, *nodes: Node):
        if not nodes:
            raise ValueError("behavior tree requires at least one node")
        self.nodes = nodes

    def tick(self, context: TickContext) -> Status:
        for node in self.nodes:
            status = node.tick(context)
            if status is not Status.SUCCESS:
                return status
        return Status.SUCCESS


class FunctionNode:
    def __init__(self, name, callback):
        self.name = name
        self.callback = callback

    def tick(self, context):
        return self.callback(context)
