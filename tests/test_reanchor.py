import json
from io import BytesIO

import numpy as np
import pytest
from reanchor.controller import ReAnchorPolicy
from reanchor.execution import Settings
from reanchor.model import ModelUnavailable, VisionBackend, unknown, validate
from reanchor.tree import FunctionNode, ReactiveSequence, Status


def sensors(x):
    return dict(
        agentview_image=np.zeros((12, 12, 3), dtype=np.uint8),
        robot0_joint_pos=[x] * 7,
        robot0_eef_pos=[x, 0.0, 0.0],
        robot0_eef_quat=[0.0, 0.0, 0.0, 1.0],
        robot0_gripper_qpos=[0.04, -0.04],
        simulator_only="not for inference",
    )


class Base:
    def __init__(self):
        self.instructions = []

    def reset_episode(self, seed):
        pass

    def predict_chunk(self, obs, instruction):
        assert "simulator_only" not in obs
        self.instructions.append(instruction)
        return np.zeros((4, 7))


class Backend:
    def __init__(self, states, *, skill=False):
        self.states = states
        self.skill = skill
        self.selections = []
        self.route_clear = True

    def observe(self, context, images):
        assert "simulator_only" not in json.dumps(context)
        t = context["current"]
        assert max(images) == t and all(b.startswith(b"\xff\xd8") for b in images.values())
        result = unknown()
        result.update(empty_gripper=True, route_clear=self.route_clear)
        if t == 2:
            result["interactions"] = [{"entity": "cup", "before": 1}]
        result["relations"] = [
            dict(
                id="cup_on_plate",
                entities=["cup", "plate"],
                evidence=t,
                confidence=0.95,
                state=self.states[t],
            )
        ]
        result["containers"] = [
            dict(target="drawer", kind="drawer", open=t >= 7, required_for=["cup_on_plate"])
        ]
        return result

    def propose(self, context, images):
        self.selections.append(context)
        assert context["candidates"] == {"Start": 0, "frame-1": 1}
        return dict(
            ranking=["frame-1", "Start"],
            clear=["frame-1", "Start"],
            confidence=0.95,
            evidence=[max(images)],
            skill=({"name": "open_drawer", "target": "drawer"} if self.skill else None),
        )


def episode(states, positions, *, skill=False, **settings):
    base, model, events = Base(), Backend(states, skill=skill), []
    policy = ReAnchorPolicy(
        base, model, emit=events.append, settings=Settings(cadence=1, **settings)
    )
    policy.reset_episode(0)
    for x in positions:
        action = policy.predict_chunk(sensors(x), "move cup")
        assert action.shape == (1, 7)
    return policy, base, model, events


def test_confirm_select_handoff_and_restore():
    policy, _, backend, events = episode(
        ["false", "false", "true", "false", "false", "false", "false", "true"],
        [0, 0.1, 0.2, 0.2, 0.2, 0.2, 0.1, 0.1],
    )
    assert [(e["step"], e["candidate"]) for e in events if e["event"] == "selected"] == [
        (5, "frame-1")
    ]
    assert any(e.get("reason") == "reached" for e in events)
    assert backend.selections[0]["budget"]["remaining"] == 598
    assert policy.phase == "monitor"


@pytest.mark.parametrize(
    "states",
    [
        ["false", "false", "true", "false", "false", "true"],
        ["false", "false", "true", "false", "unknown", "false"],
        ["false"] * 6,
    ],
)
def test_unknown_unachieved_or_self_repaired(states):
    _, _, model, events = episode(states, [0, 0.1, 0.2, 0.2, 0.2, 0.2])
    assert not model.selections
    assert not any(e["event"] == "route" for e in events)


def test_skill_checks_and_reobserves_before_routing():
    _, base, _, events = episode(
        ["false", "false", "true"] + ["false"] * 6,
        [0, 0.1, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2, 0.1],
        skill=True,
    )
    assert "open drawer" in base.instructions
    assert [e["event"] for e in events if e["event"].startswith("skill_")] == [
        "skill_started",
        "skill_verified",
    ]
    assert any(e.get("reason") == "reached" for e in events)


def test_budget_switches_once_and_episode_reset_clears_history():
    policy, _, _, events = episode(
        ["false", "false", "true"] + ["false"] * 14,
        [0, 0.1, 0.2] + [0.2] * 14,
        repair_steps=28,
        margin=8,
    )
    fallbacks = [e for e in events if e["event"] == "fallback"]
    assert len(fallbacks) == 1 and fallbacks[0]["reason"] == "reserve"
    policy.reset_episode(4)
    assert policy.phase == "monitor" and not policy.memory.frames


def test_rejects_unavailable_credentials_and_unknown_references(monkeypatch):
    monkeypatch.delenv("REANCHOR_VLM_API_KEY", raising=False)
    with pytest.raises(ValueError, match="REANCHOR_VLM_API_KEY"):
        VisionBackend.from_env()
    proposal = dict(ranking=["frame-999"], confidence=1, evidence=[3], clear=[], skill=None)
    with pytest.raises(ModelUnavailable, match="references"):
        validate("propose", proposal, {3: b"jpeg"}, ["Start"])


def test_http_contract_without_network_or_key(monkeypatch, tmp_path):
    backend = VisionBackend("https://model.invalid/chat/completions", "test", "fixture")

    backend.call_log = tmp_path / "api-calls.jsonl"

    def transport(req, timeout):
        payload = json.loads(req.data)
        assert req.get_header("Authorization") == "Bearer fixture"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["messages"][1]["content"][-1]["image_url"]["url"].startswith(
            "data:image/jpeg;base64,"
        )
        assert "fixture" not in json.dumps(payload)
        return BytesIO(
            json.dumps({"choices": [{"message": {"content": json.dumps(unknown())}}]}).encode()
        )

    monkeypatch.setattr(backend._opener, "open", transport)
    assert backend.observe({"current": 1}, {1: b"image"}) == unknown()


def test_model_timeout_and_fabricated_candidate_leave_base_in_control():
    base = Base()

    class Broken(Backend):
        def propose(self, context, images):
            if context["current"] == 5:
                raise TimeoutError()
            return dict(ranking=["missing"], confidence=1, clear=[], evidence=[], skill=None)

    events = []
    policy = ReAnchorPolicy(
        base,
        Broken(["false", "false", "true"] + ["false"] * 5),
        emit=events.append,
        settings=Settings(cadence=1),
    )
    policy.reset_episode(1)
    for x in [0, 0.1, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2]:
        policy.predict_chunk(sensors(x), "move cup")
    assert not any(e["event"] == "route" for e in events)
    assert sum(e["event"] == "abstention" for e in events) == 3


def test_unexpected_backend_error_degrades_to_unknown_observation():
    class Broken(Backend):
        def observe(self, context, images):
            if context["current"] == 5:
                raise RuntimeError("private backend details")
            return super().observe(context, images)

    events = []
    policy = ReAnchorPolicy(
        Base(), Broken(["true"] * 6), emit=events.append, settings=Settings(cadence=1)
    )
    policy.reset_episode(1)
    for x in [0, 0.1, 0.2, 0.2, 0.2, 0.2]:
        policy.predict_chunk(sensors(x), "move cup")
    failures = [e for e in events if e["event"] == "abstention"]
    assert failures == [dict(step=5, event="abstention", method="observe", error="RuntimeError")]
    assert "private backend details" not in repr(events)


def test_skill_requires_correct_container_relation_and_empty_gripper():
    from reanchor.skills import SKILLS

    reading = unknown()
    reading.update(
        empty_gripper=True,
        containers=[
            dict(target="upper drawer", kind="drawer", open=False, required_for=["bowl_stored"])
        ],
    )
    skill = SKILLS["open_drawer"]
    assert skill.can_start("upper drawer", "bowl_stored", reading)
    assert not skill.can_start("upper drawer", "cup_on_plate", reading)
    assert not skill.can_start("lower drawer", "bowl_stored", reading)
    reading["empty_gripper"] = None
    assert not skill.can_start("upper drawer", "bowl_stored", reading)


def test_stagnant_policy_after_local_handoff_falls_back_once():
    _, _, _, events = episode(
        ["false", "false", "true"] + ["false"] * 12,
        [0, 0.1, 0.2] + [0.2] * 3 + [0.1] * 9,
        stall_steps=3,
    )
    assert [e["reason"] for e in events if e["event"] == "fallback"] == ["policy_stalled"]


def test_reactive_sequence_checks_guards_before_action_branch():
    order = []
    tree = ReactiveSequence(
        FunctionNode("budget", lambda context: (order.append("budget"), Status.SUCCESS)[1]),
        FunctionNode("route", lambda context: (order.append("route"), Status.RUNNING)[1]),
        FunctionNode("policy", lambda context: (order.append("policy"), Status.RUNNING)[1]),
    )
    assert tree.tick(object()) is Status.RUNNING
    assert order == ["budget", "route"]


def test_responses_windows_profile(tmp_path, monkeypatch):
    from email.message import Message

    for name in ("CONFIG", "URL", "MODEL", "API_KEY"):
        monkeypatch.delenv("REANCHOR_VLM_" + name, raising=False)
    profile = tmp_path / "config.toml"
    profile.write_text(
        'model_provider="relay"\nmodel="vision"\n[model_providers.relay]\n'
        'base_url="https://relay.invalid/v1"\nwire_api="responses"\n'
        'experimental_bearer_token="fixture"\n'
    )
    settings = tmp_path / "local.toml"
    settings.write_text('provider_config="config.toml"')
    backend = VisionBackend.configured(local_settings=settings)

    backend.call_log = tmp_path / "api-calls.jsonl"

    def transport(request, timeout):
        assert request.full_url == "https://relay.invalid/v1/responses"
        assert request.get_header("Authorization") == "Bearer fixture"
        body = json.loads(request.data)
        image = body["input"][0]["content"][-1]
        assert body["model"] == "vision" and body["stream"]
        assert image["type"] == "input_image" and image["image_url"].startswith("data:image/")
        assert "fixture" not in str(body)
        event = {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps(unknown())}],
                    }
                ],
            },
        }
        reader = BytesIO(b"data: " + json.dumps(event).encode() + b"\n\n")
        reader.headers = Message()
        reader.headers["Content-Type"] = "text/event-stream"
        return reader

    monkeypatch.setattr(backend._opener, "open", transport)
    assert backend.observe({}, {0: b"jpeg"}) == unknown()


def test_interrupted_responses_stream():
    from email.message import Message

    from reanchor.model import _responses_payload

    stream = BytesIO(b'data: {"type":"response.created"}\n\ndata: [DONE]\n\n')
    stream.headers = Message()
    stream.headers["Content-Type"] = "text/event-stream"
    with pytest.raises(ModelUnavailable, match="before response.completed"):
        _responses_payload(stream)


@pytest.mark.parametrize("wire", ["responses", "chat"])
def test_call_log_counts_each_request_even_if_output_invalid(tmp_path, monkeypatch, wire):
    from email.message import Message
    from urllib.error import HTTPError

    backend = VisionBackend("https://relay.invalid/test", "vision", "private-token", wire_api=wire)
    backend.call_log = tmp_path / "per-case" / "api-calls.jsonl"
    usage = (
        dict(
            input_tokens=9,
            output_tokens=4,
            total_tokens=13,
            input_tokens_details={"cached_tokens": 0},
            output_tokens_details={"reasoning_tokens": 2},
        )
        if wire == "responses"
        else dict(
            prompt_tokens=9,
            completion_tokens=4,
            prompt_tokens_details={"cached_tokens": 0},
            completion_tokens_details={"reasoning_tokens": 2},
        )
    )

    def result(body):
        if wire == "responses":
            payload = {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": body}]}],
                "usage": usage,
            }
            event = {"type": "response.completed", "response": payload}
            stream = BytesIO(b"data: " + json.dumps(event).encode() + b"\n\n")
            stream.headers = Message()
            stream.headers["Content-Type"] = "text/event-stream"
        else:
            payload = {"choices": [{"message": {"content": body}}], "usage": usage}
            stream = BytesIO(json.dumps(payload).encode())
        stream.status = 200
        return stream

    replies = iter((result("{}"), result("invalid json")))

    def open_request(request, timeout):
        reply = next(replies, None)
        if reply is None:
            raise HTTPError(request.full_url, 429, "limited", {}, None)
        return reply

    monkeypatch.setattr(backend._opener, "open", open_request)
    backend.observe({"current": 4}, {})
    for _ in range(2):
        with pytest.raises(ModelUnavailable):
            backend.propose({"current": 5}, {})
    content = backend.call_log.read_text()
    rows = [json.loads(line) for line in content.splitlines()]
    assert [r["method"] for r in rows] == ["observe", "propose", "propose"]
    assert [r["status"] for r in rows] == ["ok", "error", "error"]
    assert [r["http_status"] for r in rows] == [200, 200, 429]
    assert [r["total_tokens"] for r in rows] == [13, 13, None]
    assert (rows[0]["cached_tokens"], rows[0]["reasoning_tokens"]) == (0, 2)
    assert len({r["call_id"] for r in rows}) == 3
    assert all(r["elapsed_seconds"] >= 0 for r in rows)
    assert "private-token" not in content


def test_protocol_gate_and_two_camera_judgments_precede_recovery():
    from reanchor.gated_policy import EligibilityGate, GatedPolicy
    from reanchor.model import UnknownBackend

    class Detector(UnknownBackend):
        def __init__(self):
            self.requests = []

        def detect(self, context, images):
            assert set(context) == {"instruction", "current"}
            assert set(images) == {0, 1}
            self.requests.append(context)
            return dict(decision="lost", entity="cup", relation="cup on tray", confidence=0.9)

    model, events = Detector(), []
    policy = GatedPolicy(Base(), model, emit=events.append)
    policy.reset_episode(0)
    gate = EligibilityGate(policy)
    obs = sensors(0)
    for _ in range(4):
        policy.predict_chunk(obs, "place cup on tray")
    gate(4, obs, [False], False)
    assert not policy.armed and not model.requests
    gate(4, obs, [True], False)
    assert policy.armed and not model.requests
    changed = sensors(0)
    changed["agentview_image"].fill(255)
    policy.predict_chunk(changed, "place cup on tray")
    assert len(model.requests) == 1 and not policy.confirmed
    for _ in range(3):
        policy.predict_chunk(changed, "place cup on tray")
    assert policy.confirmed and len(model.requests) == 2
    assert [e["event"] for e in events].count("suspected_rollback") == 1
    assert [e["event"] for e in events].count("gate_open") == 1


def test_cartesian_handoff_accepts_redundant_joint_configuration():
    from reanchor.cartesian_handoff import CartesianHandoffPolicy
    from reanchor.controller import ActionContext
    from reanchor.memory import Frame, Pose
    from reanchor.tree import Status

    obs = sensors(0)
    now = Pose.read(obs)
    target = Pose((0.5,)*7, now.xyz, now.quat, now.fingers)
    policy = CartesianHandoffPolicy(None, None)
    policy.reset_episode(0)
    policy._route(Frame(0, target, b"", None), clear=True)
    assert policy._tick_route(ActionContext(obs=obs, pose=now)) == Status.SUCCESS
    assert policy.phase == "continue"


def test_impossible_anchor_can_handoff_without_idle_start_route():
    from reanchor.cartesian_handoff import CartesianHandoffPolicy
    from reanchor.memory import Frame, Pose

    obs = sensors(0)
    policy = CartesianHandoffPolicy(None, None)
    policy.reset_episode(0)
    policy.repair_text = "close the drawer"
    policy._route(Frame(8, Pose.read(obs), b"", None), clear=True)
    policy._fallback("blocked")
    assert policy.phase == "final"
    assert policy.target.step == 8
    assert policy.repair_text == "close the drawer"


def test_anchor_only_handoff_uses_original_task_and_no_model_motion_calls():
    from reanchor.clearance_policy import ClearancePolicy
    from reanchor.gated_policy import EligibilityGate

    calls, events = [], []
    instruction = "turn on the stove and put the moka pot on it"

    class DecisionBackend:
        def detect(self, context, images):
            calls.append("detect")
            return dict(decision="lost", relation="stove turned off", entity="stove", confidence=1)

        def select_anchor(self, context, images):
            calls.append("select_anchor")
            assert "frame-5" in context["candidates"]
            return dict(ranking=["frame-5"], confidence=1)

    base = Base()
    policy = ClearancePolicy(base, DecisionBackend(), chunk=1, emit=events.append)
    policy.reset_episode(0)
    for t in range(12):
        policy.predict_chunk(sensors(0.1 if t == 5 else 0), instruction)
    policy.grasp_frames.append(5)
    EligibilityGate(policy)(12, sensors(0), [True], False)
    for _ in range(4):
        policy.predict_chunk(sensors(0), instruction)
    assert policy.phase == "route" and policy.target.step == 5
    before = len(base.instructions)
    action = policy.predict_chunk(sensors(0), instruction)
    assert action[0, 0] > 0 and len(base.instructions) == before
    policy.predict_chunk(sensors(0.1), instruction)
    assert calls == ["detect", "detect", "select_anchor"]
    assert any(e["event"] == "anchor_verified" for e in events)
    assert len(base.instructions) == before + 1 and set(base.instructions) == {instruction}
