"""Wire contract shared by remote vision models and local model adapters."""

from __future__ import annotations

import base64
import json
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from jsonschema import Draft7Validator

from .call_log import metered_call, record_usage
from .skills import SKILLS


def obj(**fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def array(item, limit=24):
    return {"type": "array", "items": item, "maxItems": limit}


NAME = {"type": "string", "minLength": 1, "maxLength": 120}
FRAME = {"type": "integer", "minimum": 0}
CONF = {"type": "number", "minimum": 0, "maximum": 1}
TRISTATE = {"enum": [True, False, None]}
RELATION = obj(
    id=NAME,
    entities=array(NAME, 6),
    state={"enum": ["true", "false", "unknown"]},
    confidence=CONF,
    evidence=FRAME,
)
SKILL = obj(name={"enum": list(SKILLS)}, target=NAME)
OBSERVE = obj(
    relations=array(RELATION),
    interactions=array(obj(entity=NAME, before=FRAME)),
    empty_gripper=TRISTATE,
    route_clear=TRISTATE,
    containers=array(
        obj(
            target=NAME,
            kind={"enum": ["drawer", "door"]},
            open=TRISTATE,
            required_for=array(NAME, 6),
        ),
        8,
    ),
)
PROPOSE = obj(
    ranking=array(NAME),
    confidence=CONF,
    evidence=array(FRAME, 12),
    clear=array(NAME),
    skill={"anyOf": [SKILL, {"type": "null"}]},
)
ANCHOR_SELECTION = obj(
    ranking=array(NAME),
    confidence=CONF,
)
CHANGE = obj(
    decision={"enum": ["lost", "intact", "unknown"]},
    relation={"type": "string", "maxLength": 120},
    entity={"type": "string", "maxLength": 80},
    confidence=CONF,
)
RELATION_CHECK = obj(
    decision=CHANGE["properties"]["decision"],
    relation=CHANGE["properties"]["relation"],
    entity=CHANGE["properties"]["entity"],
    confidence=CONF,
    repair_instruction={"type":"string","maxLength":160},
)
SCHEMAS = {
    "observe": OBSERVE,
    "propose": PROPOSE,
    "select_anchor": ANCHOR_SELECTION,
    "detect": CHANGE,
    "inspect_relation": RELATION_CHECK,
}
INSTRUCTIONS = {
    "inspect_relation": (
        "Two observations in chronological order. Top row: fixed camera then wrist. "
        "Bottom: crops of one changing area in the fixed image, identical location across time. "
        "Identify the task instruction's separate desired relations, then compare their states in "
        "the reference and current images. Check small switches, drawer opening, relative position "
        "and containment of each named item. Normal gripper motion or occlusion alone is insufficient. "
        "If a previously achieved relation was visibly undone, answer lost; specify the object, "
        "the positive relation to restore and one concise imperative repair_instruction in the original "
        "instruction's vocabulary. For multiple lost relations choose the earliest missing prerequisite. "
        "When supplied a hypothesis, independently test that specific relation on the two frames. "
        "If supported, reuse its entity spelling exactly. If ambiguous use unknown. Use intact for "
        "visibly preserved completed relations. Leave repair_instruction empty unless lost."
    ),
    "detect": (
        "Compare two successive observations of the same LIBERO task. Each contains "
        "an external view on the left and wrist view on the right. Judge whether an "
        "instruction-relevant relation already satisfied in the first image was undone "
        "in the second, e.g. an object visibly left its goal region or an open drawer "
        "closed. Name the lost relation and object if witnessed. Ordinary arm/camera "
        "motion or progress on another subtask is insufficient. If the relevant "
        "relationship cannot be seen, answer unknown. Both normal continuation and "
        "rollback are possible. The first image is the reference, the second current."
    ),
    "observe": (
        "Track the original instruction's goal relations, including already completed ones. "
        "Reuse stable relation and entity names from memory. Report states at the CURRENT "
        "frame with its evidence index. Occlusion is unknown. A relation becoming false "
        "is distinct from an object moving. Report an interaction only if a supplied "
        "earlier frame shows a free pre-contact pose for that entity. Identify visible "
        "containers by stable names, and name only the relations that require their opening. "
        "route_clear refers to the path to active_target. "
        "Use null for uncertain gripper, path or container observations."
    ),
    "propose": (
        "Rank supplied historical handoff candidates, including Start when appropriate, "
        "by expected full task completion within the budget. Prefer the interaction "
        "that established the lost relation. clear lists only candidate IDs for which "
        "the motion corridor appears free in the current images. Cite supplied evidence "
        "frames. Empty ranking means abstain. A skill may address a missing prerequisite "
        "only for a currently observed relevant closed container."
    ),
    "select_anchor": (
        "Rank supplied historical handoff candidates, including Start when appropriate, "
        "by expected full task completion within the budget. Prefer the interaction "
        "that established the lost relation. Return only a ranking of supplied candidate IDs "
        "and confidence. Do not provide movement commands, task instructions, skills, "
        "or robot-control actions. Empty ranking means abstain."
    ),
}


class ModelBackend(Protocol):
    def detect(self, context: dict, images: Mapping[int, bytes]) -> dict: ...
    def select_anchor(self, context: dict, images: Mapping[int, bytes]) -> dict: ...


class ModelUnavailable(RuntimeError):
    """No usable inference for this observation."""


def unknown():
    return dict(relations=[], interactions=[], empty_gripper=None, route_clear=None, containers=[])


class UnknownBackend:
    """Offline wiring smoke. Always abstains, regardless of scene content."""

    def detect(self, context, images):
        return dict(decision="unknown", relation="", entity="", confidence=0)

    def observe(self, context, images):
        return unknown()

    def propose(self, context, images):
        return dict(ranking=[], confidence=0, evidence=[], clear=[], skill=None)

    def select_anchor(self, context, images):
        return dict(ranking=[], confidence=0)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _responses_payload(response):
    if response.headers.get_content_type() == "text/event-stream":
        for line in response:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                raise ModelUnavailable("Stream ended before response.completed")
            event = json.loads(data)
            if event["type"] == "error":
                raise ModelUnavailable("Provider did not complete the response")
            if event["type"] in ("response.completed", "response.failed", "response.incomplete"):
                payload = event["response"]
                break
        else:
            raise ModelUnavailable("Incomplete response stream")
    else:
        payload = json.load(response)
    return payload


def _responses_text(payload):
    if payload.get("status") != "completed":
        raise ModelUnavailable("Incomplete provider output")
    return "".join(
        part["text"]
        for item in payload["output"]
        if item.get("type") == "message"
        for part in item["content"]
        if part.get("type") == "output_text"
    )


class VisionBackend:
    """Multimodal provider selected from environment or an explicit provider profile."""

    def __init__(self, url, model, key, *, wire_api="chat", timeout=25):
        if not url or urlsplit(url).scheme != "https" or not model or not key:
            raise ValueError(
                "Set REANCHOR_VLM_URL (full HTTPS endpoint), "
                "REANCHOR_VLM_MODEL and REANCHOR_VLM_API_KEY"
            )
        self.url, self.model, self._key = url, model, key
        self.call_log = Path("runs/reanchor-api/api-calls.jsonl")
        self.wire_api = wire_api
        self.timeout = timeout
        self._opener = build_opener(_NoRedirect())

    @classmethod
    def from_env(cls):
        return cls(
            *(os.environ.get("REANCHOR_VLM_" + name) for name in ("URL", "MODEL", "API_KEY"))
        )

    @classmethod
    def from_provider_config(cls, path):
        path = Path(path).expanduser()
        try:
            cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
            provider = cfg["model_providers"][cfg["model_provider"]]
            model = cfg["model"]
            base = provider["base_url"].rstrip("/")
            wire = provider["wire_api"]
            if wire not in ("responses", "chat"):
                raise ValueError("Unsupported provider wire_api")
            key = provider.get("experimental_bearer_token") or os.environ.get(
                provider.get("env_key", "")
            )
            if not key and provider.get("requires_openai_auth") is True:
                auth = json.loads(path.with_name("auth.json").read_text(encoding="utf-8-sig"))
                key = auth.get("OPENAI_API_KEY")
        except (
            OSError,
            KeyError,
            TypeError,
            AttributeError,
            tomllib.TOMLDecodeError,
            json.JSONDecodeError,
        ):
            raise ValueError("Cannot read the active provider or its authentication file") from None
        endpoint = "/responses" if wire == "responses" else "/chat/completions"
        return cls(base + endpoint, model, key, wire_api=wire, timeout=60)

    @classmethod
    def configured(cls, *, local_settings):
        explicit = os.environ.get("REANCHOR_VLM_CONFIG")
        if explicit:
            return cls.from_provider_config(explicit)
        if any(os.environ.get("REANCHOR_VLM_" + k) for k in ("URL", "MODEL", "API_KEY")):
            return cls.from_env()
        if local_settings.is_file():
            try:
                settings = tomllib.loads(local_settings.read_text(encoding="utf-8-sig"))
                path = Path(settings["provider_config"]).expanduser()
            except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError):
                raise ValueError("Local VLM settings require a provider_config path") from None
            return cls.from_provider_config(local_settings.parent / path)
        return cls.from_env()

    def _call(self, method, context, images):
        responses = self.wire_api == "responses"
        text_type = "input_text" if responses else "text"
        content = [{"type": text_type, "text": json.dumps(context, ensure_ascii=False)}]
        for frame, jpeg in images.items():
            data = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
            content.append({"type": text_type, "text": f"frame {frame}"})
            if responses:
                content.append({"type": "input_image", "image_url": data})
            else:
                content.append({"type": "image_url", "image_url": {"url": data}})
        system = (
            INSTRUCTIONS[method]
            + " Return one JSON object matching: "
            + json.dumps(SCHEMAS[method])
        )
        user = {"role": "user", "content": content}
        if responses:
            body = {
                "model": self.model,
                "instructions": system,
                "input": [user],
                "store": False,
                "stream": True,
            }
        else:
            body = {
                "model": self.model,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, user],
            }
        request = Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._key},
        )
        try:
            with metered_call(
                self.call_log,
                method=method,
                model=self.model,
                wire_api=self.wire_api,
                step=context.get("current"),
            ) as entry:
                with self._opener.open(request, timeout=self.timeout) as response:
                    entry["http_status"] = getattr(response, "status", None)
                    payload = _responses_payload(response) if responses else json.load(response)
                record_usage(entry, payload)
                if responses:
                    raw = _responses_text(payload)
                else:
                    raw = payload["choices"][0]["message"]["content"]
                return json.loads(raw)
        except HTTPError as exc:
            raise ModelUnavailable(f"{method} failed (HTTP {exc.code})") from None
        except (URLError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise ModelUnavailable(f"{method} failed ({type(exc).__name__})") from None

    def inspect_relation(self, context, images):
        from .relation_check import detail_views

        result = self._call("inspect_relation", context, detail_views(images))
        if not Draft7Validator(RELATION_CHECK).is_valid(result):
            raise ModelUnavailable("invalid visual comparison")
        if result["decision"] == "lost" and not all(result[k].strip() for k in ("entity","relation","repair_instruction")):
            raise ModelUnavailable("lost relation requires evidence and a repair instruction")
        return result

    def detect(self, context, images):
        raw = self._call("detect", context, images)
        if not isinstance(raw, Mapping):
            raise ModelUnavailable("invalid detection result")
        result = {key: raw.get(key) for key in ("decision", "relation", "entity", "confidence")}
        if not Draft7Validator(CHANGE).is_valid(result):
            raise ModelUnavailable("invalid detection result")
        if result["decision"] == "lost" and not (
            result["relation"].strip() and result["entity"].strip()
        ):
            raise ModelUnavailable("lost relation has no named evidence")
        return result

    def observe(self, context, images):
        return self._call("observe", context, images)

    def propose(self, context, images):
        raw = self._call("propose", context, images)
        return raw

    def select_anchor(self, context, images):
        raw = self._call("select_anchor", context, images)
        if not isinstance(raw, Mapping):
            raise ModelUnavailable("invalid anchor-selection result")
        return {key: raw.get(key) for key in ("ranking", "confidence")}


def validate(method, value, images, candidates=()):
    import math

    if not Draft7Validator(SCHEMAS[method]).is_valid(value):
        raise ModelUnavailable(f"invalid {method} structure")
    if method == "observe":
        ids = [r["id"] for r in value["relations"]]
        for relation in value["relations"]:
            if (
                relation["evidence"] != max(images)
                or not relation["entities"]
                or not math.isfinite(relation["confidence"])
            ):
                raise ModelUnavailable("invalid relation evidence")
        if len(set(ids)) != len(ids) or any(
            x["before"] not in images or x["before"] >= max(images) for x in value["interactions"]
        ):
            raise ModelUnavailable("invalid interaction evidence")
    elif method == "select_anchor":
        ranking = value["ranking"]
        if (
            not math.isfinite(value["confidence"])
            or len(set(ranking)) != len(ranking)
            or not set(ranking) <= set(candidates)
        ):
            raise ModelUnavailable("invalid anchor-selection references")
    elif method == "propose":
        ranking = value["ranking"]
        if (
            not math.isfinite(value["confidence"])
            or len(set(ranking)) != len(ranking)
            or not set(ranking) <= set(candidates)
            or not set(ranking + value["clear"]) <= set(candidates)
            or not set(value["evidence"]) <= set(images)
            or (ranking and max(images) not in value["evidence"])
        ):
            raise ModelUnavailable("invalid proposal references")
    return value
