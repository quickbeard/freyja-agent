"""Feature 006, request 2: an agent's token on the wire (FR-012 to FR-015, FR-019, FR-025;
SC-003, SC-004; tasks T028).

Every agent here is the stand-in inside the test process. Its record notes, for each request,
its path and whether it carried an ``Authorization`` header, and whether that header was
``Bearer <token>``; a small wrapper notes the JSON-RPC method of each request beside it. So a
test shows which call carried the token, and that the card request never did.

What is driven: every call a link makes over an agent that asks for a token (a hand-off
streamed and polled, an answer, the worker's check, a cancel, and the read that follows a
cancel the agent refuses), an agent that asks for none, an agent that asks while none is
configured, a card that names another place, a redirect of the JSON-RPC route, the origin
hook by itself, an add and a check with proxies in the environment, the warning of FR-019,
and an agent that starts asking for a token between two connects.
"""

import itertools
import json
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from freyja_agent.delegates import a2a_agents
from freyja_agent.delegates.a2a_agents import CredentialElsewhereError, agent_http_client
from freyja_agent.delegates.addresses import TOKENS
from freyja_agent.delegates.agent_cards import SENTENCES
from tests.a2a_stub import CARD_PATH, StubAgent, make_stub, stub_card
from tests.asgi_stream import StreamingASGITransport
from tests.conftest import A2aApp
from tests.fakes import FakeClock, ScriptedChatModel
from tests.nowhere import KEY, NEW_KEY

Events = list[tuple[str, Any]]
# Where ``make_a2a_app`` puts an environment agent that names no address, and the place a
# stand-in redirects to or a card names instead.
AGENT = ("http", "127.0.0.1", 9999)
OTHER_URL = "http://127.0.0.1:9998/"
OTHER = ("http", "127.0.0.1", 9998)
# A call time limit that makes a ``hold`` task pending, and the worker's interval.
LIMIT = 0.3
INTERVAL = 10.0
MISSING = "The agent asks for a bearer token, and none is configured for it."
BEARER = f"Bearer {KEY}".encode()
WARNING = (
    "its token is sent to an address on another machine without encryption, where others on "
    "the network path can read it"
)
REGISTRY = "freyja_agent.delegates.agent_registry"
REMOTE_HOST = "remote-agents.example"


@pytest.fixture(autouse=True)
def forget_agent_tokens() -> Iterator[None]:
    """The registry adds an environment agent's token to the process's scrubber for good;
    each test here starts and ends without one."""
    TOKENS.set((), group="agents")
    yield
    TOKENS.set((), group="agents")


@dataclass
class Methods:
    """The stand-in's app, behind a note of each request's JSON-RPC method: (path, method or
    None for a request with no JSON-RPC body, whether it carried ``Bearer <KEY>``)."""

    app: Any
    seen: list[tuple[str, str | None, bool]] = field(default_factory=list)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        messages: list[Any] = []
        body = b""
        while True:
            message = await receive()
            messages.append(message)
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        method = None
        if body:
            try:
                method = json.loads(body).get("method")
            except ValueError:
                method = None
        header = next((v for k, v in scope["headers"] if k.lower() == b"authorization"), None)
        self.seen.append((scope["path"], method, header == BEARER))

        async def replay() -> Any:
            if messages:
                return messages.pop(0)
            return await receive()

        await self.app(scope, replay, send)

    def methods(self) -> list[str]:
        return [method for _path, method, _bearer in self.seen if method is not None]


def watched(stub: StubAgent) -> Methods:
    """Put ``stub`` behind a ``Methods`` note; done before the app makes its transport."""
    wrapper = Methods(stub.app)
    stub.app = wrapper
    return wrapper


class Routed(StreamingASGITransport):
    """Requests reach the stand-in at their own scheme, host, and port, and nothing answers
    anywhere else: a request that went elsewhere than the agent's address shows."""

    def __init__(self, places: dict[tuple[str, str, int], StubAgent]) -> None:
        super().__init__(None)
        self.places = {place: StreamingASGITransport(stub.app) for place, stub in places.items()}
        self.reached: list[tuple[str, str, int | None]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        self.reached.append((url.scheme, url.host, url.port))
        found = self.places.get((url.scheme, url.host, url.port or 80))
        if found is None:
            raise httpx.ConnectError("All connection attempts failed", request=request)
        return await found.handle_async_request(request)


def numbered(name: str = "stub", **options: Any) -> StubAgent:
    """A stand-in whose tasks are numbered ``task-1``, ``task-2``, ..."""
    numbers = itertools.count(1)
    return make_stub(name, task_ids=lambda: f"task-{next(numbers)}", **options)


def handoff(message: str, call_id: str, *, task_id: str | None = None) -> AIMessage:
    args: dict[str, Any] = {"message": message}
    if task_id is not None:
        args["task_id"] = task_id
    return AIMessage(
        content="", tool_calls=[{"id": call_id, "name": "handoff_to_stub", "args": args}]
    )


def cancel(task_id: str, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": "cancel_stub_task", "args": {"task_id": task_id}}],
    )


def run(client: TestClient, thread: str, sse_events: Any, message: str = "go") -> Events:
    with client.stream("POST", f"/threads/{thread}/runs", json={"message": message}) as response:
        assert response.status_code == 200, response.read()
        return sse_events(response.iter_lines())


def tool_results(events: Events, name: str) -> list[str]:
    return [
        message["content"]
        for kind, data in events
        if kind == "update" and data["node"] == "tools"
        for message in data["data"].get("messages", [])
        if message["type"] == "tool" and message["name"] == name
    ]


def agent_entry(client: TestClient, name: str = "stub") -> dict[str, Any]:
    response = client.get("/agents")
    assert response.status_code == 200, response.text
    (found,) = [agent for agent in response.json()["agents"] if agent["name"] == name]
    return found


def tasks(client: TestClient, thread: str) -> dict[str, str]:
    response = client.get(f"/threads/{thread}/state")
    assert response.status_code == 200, response.text
    return {task["task_id"]: task["status"] for task in response.json()["agent_tasks"]}


def tick(client: TestClient, made: A2aApp) -> None:
    assert made.runtime.worker is not None
    client.portal.call(made.runtime.worker.tick)


def stand_in_state(client: TestClient, stub: StubAgent, task_id: str) -> str | None:
    """A task's state as the stand-in keeps it, read without a request."""
    task = client.portal.call(stub.task, task_id)
    return None if task is None else a2a_agents.state_name(task.status.state)


def wait_until(client: TestClient, stub: StubAgent, task_id: str, wanted: str) -> None:
    deadline = time.monotonic() + 5
    while (now := stand_in_state(client, stub, task_id)) != wanted:
        assert time.monotonic() < deadline, f"task {task_id} is {now}, not {wanted}"
        time.sleep(0.02)


def card_requests_carry_nothing(stub: StubAgent) -> None:
    """Every card request of the stand-in was made, and none carried a header."""
    cards = [carried for path, carried in stub.record.headers if path == CARD_PATH]
    assert cards and not any(cards)


def every_call_carries_the_token(stub: StubAgent) -> int:
    """Every request after the card carried ``Bearer <KEY>``; how many there were."""
    calls = [ok for path, ok in stub.record.authorized if path != CARD_PATH]
    assert calls and all(calls), stub.record.authorized
    return len(calls)


# 1. An agent that asks for a token is sent it on every call, and never with the card.


def test_every_call_to_an_agent_that_asks_for_a_token_carries_it_and_the_card_never_does(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, clock: FakeClock
) -> None:
    agent = numbered(token=KEY)
    rpc = watched(agent)
    model = ScriptedChatModel(
        script=[
            # Run 1: a question, its answer in the same task, and a task left pending.
            handoff("ask: which date", "h1"),
            handoff("Tomorrow.", "h2", task_id="task-1"),
            handoff("hold: report", "h3"),
            AIMessage(content="Pending."),
            # Run 2: the pending task canceled.
            cancel("task-2", "x1"),
            AIMessage(content="Canceled."),
            # Run 3: another pending task, which ends before its cancel.
            handoff("hold: again", "h4"),
            AIMessage(content="Pending again."),
            # Run 4: its cancel, which the agent refuses, so the task is read.
            cancel("task-3", "x2"),
            AIMessage(content="It had ended."),
        ]
    )
    made = make_a2a_app(
        model,
        {"stub": {"token": KEY, "read_only": True}},
        stubs={"stub": agent},
        a2a_call_timeout_seconds=LIMIT,
        a2a_poll_interval_seconds=INTERVAL,
    )
    with TestClient(made.app) as client:
        first = run(client, "w-1", sse_events)
        assert first[-1] == ("end", {"status": "completed"})
        assert tasks(client, "w-1") == {"task-1": "completed", "task-2": "working"}
        # The worker checks the pending task.
        clock.advance(INTERVAL)
        before = rpc.methods().count("GetTask")
        tick(client, made)
        checked = rpc.methods().count("GetTask") - before
        second = run(client, "w-1", sse_events, "Cancel it.")
        third = run(client, "w-1", sse_events, "Another.")
        agent.release()
        wait_until(client, agent, "task-3", "completed")
        fourth = run(client, "w-1", sse_events, "Cancel that one.")
        listed = agent_entry(client)

    # What was driven happened: the question, its answer, the cancel, and the ended task.
    handed = tool_results(first, "handoff_to_stub")
    assert len(handed) == 3
    assert handed[1].startswith("Agent 'stub' completed task task-1")
    assert [m.text for m in agent.record.messages] == [
        "ask: which date",
        "Tomorrow.",
        "hold: report",
        "hold: again",
    ]
    assert tool_results(second, "cancel_stub_task") == ["Agent 'stub' canceled task task-2."]
    assert tool_results(third, "handoff_to_stub")[0].startswith("Agent 'stub' is still working")
    (ended,) = tool_results(fourth, "cancel_stub_task")
    assert ended.startswith("Agent 'stub' task task-3 had already ended, so it was not canceled.")
    # The agent refused the second cancel before its executor saw it: the task had ended.
    assert agent.record.cancels == ["task-2"]
    assert checked == 1
    assert (listed["token_hint"], listed["credential"], listed["state"]) == (
        "0001",
        "bearer",
        "reachable",
    )

    # Every call carried the token: the stream of each message, the worker's read, each
    # cancel, and the read after the refused cancel. The card never did.
    methods = rpc.methods()
    assert methods.count("SendStreamingMessage") == 4
    assert methods.count("CancelTask") == 2
    # The worker's check and the read after the refused cancel.
    assert methods.count("GetTask") == 2
    assert all(bearer for _path, method, bearer in rpc.seen if method is not None)
    assert every_call_carries_the_token(agent) == len(methods)
    card_requests_carry_nothing(agent)


def test_a_hand_off_to_an_agent_that_does_not_stream_carries_the_token_on_the_send_and_polls(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(a2a_agents, "POLL_SECONDS", 0.05)
    agent = make_stub("stub", card=stub_card("stub", streaming=False), token=KEY)
    rpc = watched(agent)
    model = ScriptedChatModel(script=[handoff("slow 0.3", "h1")])
    made = make_a2a_app(model, {"stub": {"token": KEY, "read_only": True}}, stubs={"stub": agent})
    with TestClient(made.app) as client:
        events = run(client, "p-1", sse_events)

    (result,) = tool_results(events, "handoff_to_stub")
    assert result.startswith("Agent 'stub' completed task ")
    methods = rpc.methods()
    assert methods[0] == "SendMessage" and methods.count("SendMessage") == 1
    assert methods.count("GetTask") >= 1
    assert set(methods) == {"SendMessage", "GetTask"}
    assert every_call_carries_the_token(agent) == len(methods)
    card_requests_carry_nothing(agent)


# 2. An agent that asks for none is sent none, whatever is configured.


def test_an_agent_that_asks_for_no_credential_is_sent_none_though_a_token_is_configured(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    agent = make_stub("stub")
    model = ScriptedChatModel(script=[handoff("Hello.", "h1")])
    made = make_a2a_app(model, {"stub": {"token": KEY, "read_only": True}}, stubs={"stub": agent})
    with TestClient(made.app) as client:
        events = run(client, "n-1", sse_events)
        listed = agent_entry(client)

    (result,) = tool_results(events, "handoff_to_stub")
    assert result.startswith("Agent 'stub' completed task ")
    assert [m.text for m in agent.record.messages] == ["Hello."]
    paths = [path for path, _carried in agent.record.headers]
    assert CARD_PATH in paths and any(path != CARD_PATH for path in paths)
    assert not any(carried for _path, carried in agent.record.headers)
    assert (listed["token_hint"], listed["credential"]) == ("0001", "none")


# 3. An agent that asks for a token while none is configured is not used.


def test_an_agent_that_asks_for_a_token_while_none_is_configured_is_unreachable(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    agent = make_stub("stub", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1")])
    made = make_a2a_app(model, {"stub": {"read_only": True}}, stubs={"stub": agent})
    with TestClient(made.app) as client:
        listed = agent_entry(client)
        checked = client.post("/agents/env.stub/check")
        events = run(client, "m-1", sse_events)

    assert SENTENCES["credential_missing"] == MISSING
    assert (listed["state"], listed["reason"], listed["token_hint"]) == (
        "unreachable",
        MISSING,
        None,
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["usable"] is False
    assert (checked.json()["reason"], checked.json()["message"]) == ("credential_missing", MISSING)
    (result,) = tool_results(events, "handoff_to_stub")
    assert result == f"Agent 'stub' cannot be used: {MISSING}"
    # Only the card was asked for, at the start, by the check, and by the hand-off.
    assert agent.record.messages == []
    assert len(agent.record.headers) >= 3
    assert agent.record.headers == [(CARD_PATH, False)] * len(agent.record.headers)


# 4. A card that names another place changes nothing of where requests go.


@pytest.mark.parametrize(
    ("options", "elsewhere"),
    [
        pytest.param({"card_host": "elsewhere.example"}, ("http", "elsewhere.example", 9999)),
        pytest.param({"card_scheme": "https"}, ("https", "127.0.0.1", 9999)),
    ],
    ids=["another-host", "https"],
)
def test_a_card_that_names_another_place_leaves_every_request_at_the_configured_address(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    options: dict[str, Any],
    elsewhere: tuple[str, str, int],
) -> None:
    agent = make_stub("stub", token=KEY, **options)
    assert agent.card.supported_interfaces[0].url != "http://127.0.0.1:9999/"
    decoy = make_stub("decoy", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1")])
    made = make_a2a_app(model, {"stub": {"token": KEY, "read_only": True}}, stubs={"stub": agent})
    routed = Routed({AGENT: agent, elsewhere: decoy})
    made.transports["stub"] = routed
    with TestClient(made.app) as client:
        events = run(client, "e-1", sse_events)

    (result,) = tool_results(events, "handoff_to_stub")
    assert result.startswith("Agent 'stub' completed task ")
    assert [m.text for m in agent.record.messages] == ["Hello."]
    assert set(routed.reached) == {AGENT}
    assert decoy.record.headers == []
    every_call_carries_the_token(agent)
    card_requests_carry_nothing(agent)


# 5. A redirect of the JSON-RPC route is not followed.


def test_a_redirect_of_the_rpc_route_is_not_followed_and_its_target_gets_nothing(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    agent = make_stub("stub", token=KEY, redirect_rpc_to=OTHER_URL)
    target = make_stub("target", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1")])
    made = make_a2a_app(model, {"stub": {"token": KEY, "read_only": True}}, stubs={"stub": agent})
    routed = Routed({AGENT: agent, OTHER: target})
    made.transports["stub"] = routed
    with TestClient(made.app) as client:
        events = run(client, "r-1", sse_events)

    (result,) = tool_results(events, "handoff_to_stub")
    # The 307 is the agent's answer, which is not followed.
    assert result.startswith("Agent 'stub' answered with an error: HTTP Error 307"), result
    assert set(routed.reached) == {AGENT}
    assert target.record.headers == [] and target.record.messages == []
    # The JSON-RPC request reached the agent's own address once, with the token.
    calls = [ok for path, ok in agent.record.authorized if path != CARD_PATH]
    assert calls == [True]
    card_requests_carry_nothing(agent)


# 6. The origin hook, on the link's client by itself.


async def test_the_link_s_client_refuses_to_carry_a_credential_to_another_origin() -> None:
    reached: list[httpx.URL] = []

    def answer(request: httpx.Request) -> httpx.Response:
        reached.append(request.url)
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(answer)
    http = agent_http_client(
        "x", "http://127.0.0.1:9", transport=lambda _name, _url: transport, timeout=1
    )
    carried = {"Authorization": f"Bearer {KEY}"}
    try:
        for elsewhere in (
            "http://elsewhere.example:9/",
            "http://127.0.0.1:10/",
            "https://127.0.0.1:9/",
            "http://localhost:9/",
        ):
            with pytest.raises(CredentialElsewhereError) as refused:
                await http.post(elsewhere, headers=carried, json={})
            assert KEY not in str(refused.value) and "example" not in str(refused.value)
        assert reached == []
        # The same origin, written another way, passes; so does a request with no credential.
        same = await http.post("HTTP://127.0.0.1:9/a2a", headers=carried, json={})
        bare = await http.get("http://elsewhere.example:9/")
    finally:
        await http.aclose()
    assert (same.status_code, bare.status_code) == (200, 200)
    assert [(url.host, url.port) for url in reached] == [
        ("127.0.0.1", 9),
        ("elsewhere.example", 9),
    ]


async def test_the_origin_hook_takes_a_scheme_s_own_port_for_the_port_left_out() -> None:
    reached: list[httpx.URL] = []

    def answer(request: httpx.Request) -> httpx.Response:
        reached.append(request.url)
        return httpx.Response(200)

    transport = httpx.MockTransport(answer)
    http = agent_http_client(
        "x", "https://agent.example", transport=lambda _name, _url: transport, timeout=1
    )
    carried = {"Authorization": f"Bearer {NEW_KEY}"}
    try:
        await http.get("https://agent.example:443/x", headers=carried)
        with pytest.raises(CredentialElsewhereError):
            await http.get("http://agent.example:443/x", headers=carried)
    finally:
        await http.aclose()
    assert len(reached) == 1


# 7. An add and a check read the card and nothing else, with proxies in the environment.


def test_an_add_and_a_check_read_the_card_and_nothing_else_with_proxies_set(
    make_a2a_app: Callable[..., A2aApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    url = "http://127.0.0.1:9761"
    agent = make_stub("helper")
    made = make_a2a_app(ScriptedChatModel(), {})
    transport = made.add_stub(url, agent)
    with TestClient(made.app) as client:
        added = client.post("/agents", json={"name": "helper", "url": url})
        assert added.status_code == 201, added.text
        checked = client.post(f"/agents/{added.json()['id']}/check")

    assert checked.status_code == 200, checked.text
    assert checked.json()["usable"] is True
    assert added.json()["credential"] == "none"
    assert len(transport.requests) == 2
    assert {(r.method, r.host, r.port, r.path) for r in transport.requests} == {
        ("GET", "127.0.0.1", 9761, CARD_PATH)
    }
    assert agent.record.headers == [(CARD_PATH, False), (CARD_PATH, False)]


# 8. The warning of FR-019.


def test_an_environment_agent_with_a_token_at_a_remote_http_address_is_warned_about(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger=REGISTRY)
    made = make_a2a_app(
        ScriptedChatModel(),
        {"desk": {"url": f"http://{REMOTE_HOST}:9443", "token": KEY, "read_only": True}},
        a2a_agent_hosts=[f"{REMOTE_HOST}:9443"],
    )
    with TestClient(made.app) as client:
        state = agent_entry(client, "desk")["state"]

    assert state == "reachable"
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == REGISTRY and record.levelno == logging.WARNING
    ]
    assert lines == [f"Agent desk: {WARNING}"]
    for line in logged_lines(caplog):
        assert REMOTE_HOST not in line and "9443" not in line and KEY not in line


@pytest.mark.parametrize(
    ("entry", "hosts"),
    [
        pytest.param(
            {"url": f"https://{REMOTE_HOST}:9443", "token": KEY},
            [f"{REMOTE_HOST}:9443"],
            id="remote-https",
        ),
        pytest.param({"url": "http://127.0.0.1:9999", "token": KEY}, [], id="local-http"),
        pytest.param({"url": f"http://{REMOTE_HOST}:9443"}, [f"{REMOTE_HOST}:9443"], id="no-token"),
    ],
)
def test_no_warning_for_encryption_this_machine_or_no_token(
    make_a2a_app: Callable[..., A2aApp],
    caplog: pytest.LogCaptureFixture,
    entry: dict[str, Any],
    hosts: list[str],
) -> None:
    caplog.set_level(logging.WARNING, logger=REGISTRY)
    made = make_a2a_app(ScriptedChatModel(), {"desk": entry}, a2a_agent_hosts=hosts)
    with TestClient(made.app) as client:
        assert agent_entry(client, "desk")["state"] == "reachable"
    assert not any(WARNING in record.getMessage() for record in caplog.records)


def logged_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [caplog.handler.format(record) for record in caplog.records]


# 9. An agent that starts asking for a token between two connects.


def test_an_agent_that_starts_asking_for_a_token_is_unusable_after_the_next_connect(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    before = make_stub("stub")
    after = make_stub("stub", token=KEY)
    model = ScriptedChatModel(
        script=[handoff("Before.", "h1"), AIMessage(content="Done."), handoff("After.", "h2")]
    )
    made = make_a2a_app(model, {"stub": {"read_only": True}}, stubs={"stub": before})
    with TestClient(made.app) as client:
        first = run(client, "s-1", sse_events)
        assert client.post("/agents/env.stub/check").json()["usable"] is True
        # The agent now asks for a token: the same address answers with the new stand-in.
        made.transports["stub"].app = after.app
        checked = client.post("/agents/env.stub/check").json()
        second = run(client, "s-1", sse_events, "Again.")
        listed = agent_entry(client)

    assert tool_results(first, "handoff_to_stub")[0].startswith("Agent 'stub' completed task ")
    assert [m.text for m in before.record.messages] == ["Before."]
    # The first stand-in was never sent a header: it asked for none.
    assert before.record.headers and not any(c for _p, c in before.record.headers)
    assert (checked["usable"], checked["reason"]) == (False, "credential_missing")
    assert tool_results(second, "handoff_to_stub") == [f"Agent 'stub' cannot be used: {MISSING}"]
    assert (listed["state"], listed["reason"]) == ("unreachable", MISSING)
    # The second only had its card asked for, without a header, and got no message.
    assert after.record.messages == []
    assert after.record.headers
    assert set(after.record.headers) == {(CARD_PATH, False)}
