"""Edge-side perception baseline for LIBERO-Rollback videos.

Scope (see ``docs/reanchor-edge-model-plan.md`` work package 2): decode the
recorded agent-view video of a finished episode, run a lightweight open-source
instance segmenter per sampled frame, maintain track identities, and emit one
structured JSONL record per frame plus a per-video summary.

Deliberately *not* done here: task-predicate truth. Without depth or object
poses the pipeline can only emit 2-D pair geometry, so every task predicate is
reported as ``unknown`` with an explicit reason (plan: "无法观测的接触事件输出
未知"). Truth comparison is a separate offline step against the simulator
labels.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = 1
