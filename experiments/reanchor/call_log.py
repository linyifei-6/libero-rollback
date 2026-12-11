"""Append one metering record per VLM request, including unsuccessful requests."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic
from urllib.error import HTTPError
from uuid import uuid4


class CallLogError(RuntimeError):
    """The per-call metering file could not be opened or written."""


def _count(usage, field):
    value = usage.get(field)
    return value if type(value) is int and value >= 0 else None


def record_usage(record, payload):
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    chat = record["wire_api"] == "chat"
    for name, key in (
        ("input_tokens", "prompt_tokens" if chat else "input_tokens"),
        ("output_tokens", "completion_tokens" if chat else "output_tokens"),
        ("total_tokens", "total_tokens"),
    ):
        record[name] = _count(usage, key)
    if record["total_tokens"] is None and None not in (
        record["input_tokens"],
        record["output_tokens"],
    ):
        record["total_tokens"] = record["input_tokens"] + record["output_tokens"]
    for field, counts in (
        ("cached_tokens", "prompt_tokens_details" if chat else "input_tokens_details"),
        ("reasoning_tokens", "completion_tokens_details" if chat else "output_tokens_details"),
    ):
        detail = usage.get(counts)
        if isinstance(detail, dict):
            record[field] = _count(detail, field)


@contextmanager
def metered_call(path, *, method, model, wire_api, step):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        log = path.open("a", encoding="utf-8")
    except OSError as exc:
        raise CallLogError("Cannot open API call log") from exc
    row = dict(
        call_id=uuid4().hex,
        started_at=datetime.now(UTC).isoformat(),
        method=method,
        model=model,
        wire_api=wire_api,
        step=step,
        status="interrupted",
        http_status=None,
        error_type=None,
        input_tokens=None,
        output_tokens=None,
        total_tokens=None,
        cached_tokens=None,
        reasoning_tokens=None,
    )
    start = monotonic()
    try:
        yield row
        row["status"] = "ok"
    except Exception as exc:
        row.update(status="error", error_type=type(exc).__name__)
        if isinstance(exc, HTTPError):
            row["http_status"] = exc.code
        raise
    finally:
        row["elapsed_seconds"] = round(monotonic() - start, 6)
        try:
            with log:
                log.write(json.dumps(row, allow_nan=False) + "\n")
        except OSError as exc:
            raise CallLogError("Cannot persist API call log") from exc
