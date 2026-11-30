"""Feature 006, request 3: a refused credential and a failed connection, each with its fixed
reason (FR-016, FR-017, FR-027; SC-009, SC-012; tasks T049, T050).

Every agent here is the stand-in inside the test process. The refusals are met at an agent
on a remote host the deployment lists, whose stand-in asks for ``KEY`` while Freyja is given
``NEW_KEY``; a stand-in's expected token is changed between two runs where a test needs it
to accept a message first. A small wrapper (``watched``) notes each request's JSON-RPC
method beside the stand-in's own record, so a test shows which call was refused and that it
was not sent again.

The card reasons are reached through the transport of a remote agent, ``CheckedTransport``,
with the resolver and the dialler of ``tests/test_agent_transport.py``: a name that leads to
a loopback address, a name that does not resolve, and a TLS listener on loopback whose
certificate no authority signed. No network and no name service are used.

What is driven: a hand-off, an answer, and a cancel the agent refuses, a pending task's
check, a message accepted after a refusal, a new registry, the polling of an agent that does
not stream, an agent that asks for a credential its card does not declare, an agent that
asks for a token while none is configured, and each card reason, at the start and when it is
found later. Every line logged at WARNING is searched for the token and the host.
"""

import asyncio
import contextlib
import datetime
import logging
import socket
import ssl
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from a2a.client.errors import A2AClientError
from a2a.client.transports.http_helpers import handle_http_exceptions
from a2a.types import Message, Part, Role, StreamResponse, Task, TaskState, TaskStatus
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from freyja_agent.config import A2aAgentConfig
from freyja_agent.delegates import a2a_agents, a2a_tools
from freyja_agent.delegates.a2a_tools import pending_text
from freyja_agent.delegates.addresses import TOKENS
from freyja_agent.delegates.agent_cards import SENTENCES, Refusal
from freyja_agent.delegates.agent_transport import CheckedTransport
from freyja_agent.delegates.delegation_worker import DelegationWorker
from tests.a2a_stub import CARD_PATH, StubAgent, make_stub, stub_card
from tests.asgi_stream import StreamingASGITransport
from tests.conftest import A2aApp
from tests.fakes import FakeClock, ScriptedChatModel
from tests.nowhere import KEY, MARK, NEW_KEY, holds_host, no_host, no_key
from tests.test_agent_credentials_wire import (
    Methods,
    agent_entry,
    cancel,
    handoff,
    numbered,
    run,
    tasks,
    tick,
    tool_results,
    watched,
)
from tests.test_agent_transport import ALLOWED, Dialler, resolver
from tests.test_agents_startup import REGISTRY, seed_task

Events = list[tuple[str, Any]]

REMOTE_HOST = "remote-agents.example"
REMOTE_PORT = 9443
REMOTE_URL = f"https://{REMOTE_HOST}:{REMOTE_PORT}"
AGENT_HOSTS = [f"{REMOTE_HOST}:{REMOTE_PORT}"]
# A call time limit that makes a ``hold`` task pending, the worker's interval, and the age at
# which a pending task is given up.
LIMIT = 0.3
INTERVAL = 10.0
MAX_AGE = 1000.0
# The logger of the A2A SDK's server, which here is the stand-in's alone.
STAND_IN_SERVER = "a2a.server"

# The sentences of contracts/agents-api.md, "Reasons and their sentences", written out here
# so that a change of either side shows.
REFUSED = "The agent refused the credential Freyja presented."
STAYS = "The task stays pending."
UNDECLARED = "The agent asks for a credential its card does not declare."
CARD_NEEDS = "The agent's card cannot be read without a credential."
CERTIFICATE = "The agent's certificate was not accepted."
FORBIDDEN = "The agent's host leads to an address agents may not be at."
UNRESOLVED = "The agent's host name could not be resolved."
MISSING = "The agent asks for a bearer token, and none is configured for it."
REASONS = {
    "credential_refused": REFUSED,
    "undeclared_credential": UNDECLARED,
    "card_needs_credential": CARD_NEEDS,
    "certificate": CERTIFICATE,
    "host_forbidden": FORBIDDEN,
    "name_unresolved": UNRESOLVED,
}
# What a library says of these failures, none of which a reason may hold.
LIBRARY_TEXT = (
    "SSL",
    "verify failed",
    "self-signed",
    "self signed",
    "Errno",
    "gaierror",
    "Name or service",
    "httpx",
    "httpcore",
    "ConnectError",
    "HTTPStatusError",
    "401",
    "403",
    "Unauthorized",
    "Bearer",
    "stand-in",
)


@pytest.fixture(autouse=True)
def forget_agent_tokens() -> Iterator[None]:
    """The registry adds an environment agent's token to the process's scrubber for good;
    each test here starts and ends without one."""
    TOKENS.set((), group="agents")
    yield
    TOKENS.set((), group="agents")


@pytest.fixture(autouse=True)
def warnings_kept(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)


def remote_agent(
    make_a2a_app: Callable[..., A2aApp],
    model: ScriptedChatModel,
    stub: StubAgent,
    *,
    token: str | None = NEW_KEY,
    read_only: bool = True,
    **overrides: Any,
) -> A2aApp:
    """The app with one environment agent, ``stub``, at the remote address, given ``token``."""
    entry: dict[str, Any] = {"url": REMOTE_URL, "read_only": read_only}
    if token is not None:
        entry["token"] = token
    settings: dict[str, Any] = {
        "a2a_call_timeout_seconds": LIMIT,
        "a2a_poll_interval_seconds": INTERVAL,
        "a2a_task_max_age_seconds": MAX_AGE,
        **overrides,
    }
    return make_a2a_app(
        model, {"stub": entry}, stubs={"stub": stub}, a2a_agent_hosts=AGENT_HOSTS, **settings
    )


def catalog_error(client: TestClient, name: str = "stub") -> str | None:
    """The agent's ``error`` in the catalog, ``GET /tools``."""
    response = client.get("/tools")
    assert response.status_code == 200, response.text
    (found,) = [agent for agent in response.json()["agents"] if agent["name"] == name]
    return found["error"]


def resume(client: TestClient, thread: str, paused: Events, sse_events: Any) -> Events:
    """Approve the call the run paused on, and read the resumed run to its end."""
    kind, pause = paused[-1]
    assert kind == "interrupt", paused[-1]
    body = {"interrupt_id": pause["interrupt_id"], "decisions": [{"type": "approve"}]}
    with client.stream("POST", f"/threads/{thread}/resume", json=body) as response:
        assert response.status_code == 200, response.read()
        return sse_events(response.iter_lines())


def calls(stub: StubAgent) -> list[tuple[bool, bool]]:
    """Each request after the card's: (whether it carried a header, whether that header was
    the token the stand-in asks for)."""
    carried = [present for path, present in stub.record.headers if path != CARD_PATH]
    right = [ok for path, ok in stub.record.authorized if path != CARD_PATH]
    return list(zip(carried, right, strict=True))


def warned(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every line logged at WARNING or above, the stand-in's server's left out."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING and not record.name.startswith(STAND_IN_SERVER)
    ]


def refusal_lines(caplog: pytest.LogCaptureFixture, request: str, sentence: str) -> list[str]:
    """The lines that say the agent refused a request of the kind ``request``."""
    start = f"Agent stub refused a request ({request}): {sentence}"
    return [line for line in warned(caplog) if line.startswith(start)]


def log_holds_no_token_or_host(caplog: pytest.LogCaptureFixture) -> None:
    """No line logged, as a handler writes it, holds a token or the agent's host or port."""
    lines = [
        caplog.handler.format(record)
        for record in caplog.records
        if not record.name.startswith(STAND_IN_SERVER)
    ]
    assert lines, "nothing was logged"
    no_key(lines, MARK)
    no_host(lines, REMOTE_HOST)
    for line in lines:
        assert f":{REMOTE_PORT}" not in line, line


def a_reason_in_the_service_s_words(sentence: str) -> None:
    """A reason holds no token, address, host, or text of a library's."""
    for part in (KEY, NEW_KEY, MARK, "127.0.0.1", str(REMOTE_PORT), ALLOWED, *LIBRARY_TEXT):
        assert part not in sentence, (part, sentence)
    assert not holds_host(sentence, REMOTE_HOST)


def test_every_reason_has_the_contract_s_sentence_in_the_service_s_own_words() -> None:
    found = {code: sentence for code, sentence in SENTENCES.items() if code in REASONS}
    assert found == REASONS
    for sentence in found.values():
        a_reason_in_the_service_s_words(sentence)


# 1. A hand-off, an answer, and a cancel the agent refuses.


def test_a_refused_hand_off_is_an_error_result_sent_once_and_the_run_goes_on(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    stub = make_stub("stub", token=KEY)
    rpc = watched(stub)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1"), AIMessage(content="Carried on.")])
    # Not read-only: the message waits for a person, and is sent once they approve it.
    made = remote_agent(make_a2a_app, model, stub, read_only=False)
    with TestClient(made.app) as client:
        paused = run(client, "r-1", sse_events)
        before_approval = calls(stub)
        events = resume(client, "r-1", paused, sse_events)
        listed = agent_entry(client)
        error = catalog_error(client)

    assert before_approval == []
    (result,) = tool_results(events, "handoff_to_stub")
    assert result == "Agent 'stub' refused the credential Freyja presented."
    # The run went on: the model was asked again after the error result.
    assert events[-1] == ("end", {"status": "completed"})
    assert model.calls == 2
    # One message request, which carried Freyja's token and was refused; nothing again.
    assert rpc.methods() == ["SendStreamingMessage"]
    assert calls(stub) == [(True, False)]
    assert stub.record.messages == []
    assert (listed["state"], listed["reason"]) == ("unreachable", REFUSED)
    assert error == REFUSED
    assert len(refusal_lines(caplog, "message", REFUSED)) == 1
    log_holds_no_token_or_host(caplog)


def test_a_refused_answer_is_an_error_result_sent_once(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    stub = numbered(token=NEW_KEY)
    rpc = watched(stub)
    model = ScriptedChatModel(
        script=[
            handoff("ask: which date", "h1"),
            AIMessage(content="It asks."),
            handoff("Tomorrow.", "h2", task_id="task-1"),
            AIMessage(content="Carried on."),
        ]
    )
    made = remote_agent(make_a2a_app, model, stub)
    with TestClient(made.app) as client:
        first = run(client, "a-1", sse_events)
        # The agent now asks for another token than the one Freyja has.
        stub.token = KEY
        second = run(client, "a-1", sse_events, "Tomorrow.")
        listed = agent_entry(client)
        error = catalog_error(client)
        state = tasks(client, "a-1")

    assert tool_results(first, "handoff_to_stub")[0].startswith("Agent 'stub' needs input")
    (result,) = tool_results(second, "handoff_to_stub")
    # An answer is to a task that exists, which stays pending (contracts/agents-api.md).
    assert result == "Agent 'stub' refused the credential Freyja presented. The task stays pending."
    assert second[-1] == ("end", {"status": "completed"})
    assert [m.text for m in stub.record.messages] == ["ask: which date"]
    assert rpc.methods() == ["SendStreamingMessage", "SendStreamingMessage"]
    assert calls(stub) == [(True, True), (True, False)]
    assert state == {"task-1": "input_required"}
    assert (listed["state"], listed["reason"], error) == ("unreachable", REFUSED, REFUSED)
    assert len(refusal_lines(caplog, "message", REFUSED)) == 1
    log_holds_no_token_or_host(caplog)


def test_a_refused_cancel_is_a_refusal_not_an_agent_out_of_reach_and_the_task_stays(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    stub = numbered(token=NEW_KEY)
    rpc = watched(stub)
    model = ScriptedChatModel(
        script=[
            handoff("hold: report", "h1"),
            AIMessage(content="Pending."),
            cancel("task-1", "x1"),
            AIMessage(content="Carried on."),
        ]
    )
    made = remote_agent(make_a2a_app, model, stub)
    with TestClient(made.app) as client:
        run(client, "c-1", sse_events)
        assert tasks(client, "c-1") == {"task-1": "working"}
        stub.token = KEY
        events = run(client, "c-1", sse_events, "Cancel it.")
        listed = agent_entry(client)
        error = catalog_error(client)
        state = tasks(client, "c-1")
        stub.release()

    (result,) = tool_results(events, "cancel_stub_task")
    assert result == (
        "Agent 'stub' refused the credential Freyja presented. The task stays pending."
    )
    assert "could not be reached" not in result
    assert events[-1] == ("end", {"status": "completed"})
    assert rpc.methods() == ["SendStreamingMessage", "CancelTask"]
    assert calls(stub) == [(True, True), (True, False)]
    assert stub.record.cancels == []
    assert state == {"task-1": "working"}
    assert (listed["state"], listed["reason"], error) == ("unreachable", REFUSED, REFUSED)
    assert len(refusal_lines(caplog, "cancel", REFUSED)) == 1
    log_holds_no_token_or_host(caplog)


# 2. A pending task's check, and what lets the worker read it again (FR-017).


def pending_agent(
    make_a2a_app: Callable[..., A2aApp], model: ScriptedChatModel
) -> tuple[A2aApp, StubAgent, Methods]:
    """An app whose agent takes Freyja's token until a test makes it ask for ``KEY``; its
    tasks are numbered ``task-1``, ``task-2``, ..."""
    stub = numbered(token=NEW_KEY)
    rpc = watched(stub)
    made = remote_agent(make_a2a_app, model, stub)
    return made, stub, rpc


def test_a_refused_check_is_made_once_and_the_task_stays_pending_until_its_maximum_age(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    model = ScriptedChatModel(script=[handoff("hold: report", "h1"), AIMessage(content="Held.")])
    made, stub, rpc = pending_agent(make_a2a_app, model)
    with TestClient(made.app) as client:
        run(client, "p-1", sse_events)
        assert tasks(client, "p-1") == {"task-1": "working"}
        stub.token = KEY
        before = len(stub.record.headers)
        clock.advance(INTERVAL)
        tick(client, made)
        refused = stub.record.headers[before:]
        after_refusal = len(stub.record.headers)
        for _ in range(3):
            clock.advance(INTERVAL)
            tick(client, made)
        quiet = len(stub.record.headers) - after_refusal
        still = tasks(client, "p-1")
        listed = agent_entry(client)
        error = catalog_error(client)
        clock.advance(MAX_AGE)
        tick(client, made)
        aged = tasks(client, "p-1")
        stub.release()

    # One refused read of the task, and nothing over the following ticks.
    assert len(refused) == 1 and refused[0][0] != CARD_PATH
    assert rpc.methods() == ["SendStreamingMessage", "GetTask"]
    assert calls(stub) == [(True, True), (True, False)]
    assert quiet == 0
    assert still == {"task-1": "working"}
    assert (listed["state"], listed["reason"], error) == ("unreachable", REFUSED, REFUSED)
    # The task is still given up at the maximum age, with nothing sent for it.
    assert aged == {"task-1": "given_up"}
    assert len(stub.record.headers) == after_refusal
    assert len(refusal_lines(caplog, "task status", REFUSED)) == 1
    log_holds_no_token_or_host(caplog)


def test_after_a_message_a_run_sent_is_accepted_the_worker_reads_the_task_again(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    model = ScriptedChatModel(
        script=[
            handoff("hold: report", "h1"),
            AIMessage(content="Held."),
            handoff("Hello.", "h2"),
            AIMessage(content="Greeted."),
        ]
    )
    made, stub, rpc = pending_agent(make_a2a_app, model)
    with TestClient(made.app) as client:
        run(client, "p-1", sse_events)
        stub.token = KEY
        clock.advance(INTERVAL)
        tick(client, made)
        clock.advance(INTERVAL)
        tick(client, made)
        assert rpc.methods().count("GetTask") == 1
        # The agent takes Freyja's token again, and a run's message is accepted.
        stub.token = NEW_KEY
        greeted = run(client, "p-1", sse_events, "Greet it.")
        clock.advance(INTERVAL)
        tick(client, made)
        listed = agent_entry(client)
        state = tasks(client, "p-1")
        stub.release()

    assert tool_results(greeted, "handoff_to_stub")[0].startswith("Agent 'stub' completed task ")
    assert [m.text for m in stub.record.messages] == ["hold: report", "Hello."]
    assert rpc.methods() == [
        "SendStreamingMessage",
        "GetTask",
        "SendStreamingMessage",
        "GetTask",
    ]
    # The refused read, then the accepted message and the read it let the worker make.
    assert calls(stub) == [(True, True), (True, False), (True, True), (True, True)]
    assert state["task-1"] == "working"
    assert listed["state"] == "reachable"
    log_holds_no_token_or_host(caplog)


def test_a_check_of_the_card_does_not_let_the_worker_read_a_refused_agent_s_task(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    """FR-017 names three events that let the worker read again; a check that reads the
    card, which carries no token, is none of them."""
    model = ScriptedChatModel(script=[handoff("hold: report", "h1"), AIMessage(content="Held.")])
    made, stub, rpc = pending_agent(make_a2a_app, model)
    with TestClient(made.app) as client:
        run(client, "p-1", sse_events)
        stub.token = KEY
        tick(client, made)
        checked = client.post("/agents/env.stub/check")
        # The card can be used, and the refusal still stands until FR-017 lifts it: the
        # list keeps saying so, as the worker keeps to it (review of request 3).
        listed = agent_entry(client)
        error = catalog_error(client)
        for _ in range(2):
            clock.advance(INTERVAL)
            tick(client, made)
        state = tasks(client, "p-1")
        stub.release()

    assert checked.status_code == 200, checked.text
    assert checked.json()["usable"] is True
    assert (listed["state"], listed["reason"], error) == ("unreachable", REFUSED, REFUSED)
    assert rpc.methods() == ["SendStreamingMessage", "GetTask"]
    assert calls(stub) == [(True, True), (True, False)]
    assert state == {"task-1": "working"}
    log_holds_no_token_or_host(caplog)


@pytest.mark.parametrize(
    ("token", "accepted"),
    [pytest.param(NEW_KEY, False, id="restart"), pytest.param(KEY, True, id="token-change")],
)
def test_a_new_registry_reads_the_task_again(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
    token: str,
    accepted: bool,
) -> None:
    model = ScriptedChatModel(script=[handoff("hold: report", "h1"), AIMessage(content="Held.")])
    made, stub, rpc = pending_agent(make_a2a_app, model)
    with TestClient(made.app) as client:
        run(client, "p-1", sse_events)
        stub.token = KEY
        tick(client, made)
        tick(client, made)
    assert rpc.methods().count("GetTask") == 1

    # The service starts again on the same database, with the same token or another.
    again = remote_agent(
        make_a2a_app,
        ScriptedChatModel(),
        stub,
        token=token,
        saver=made.saver,
        store=made.store,
        locks=made.locks,
    )
    with TestClient(again.app) as client:
        clock.advance(INTERVAL)
        tick(client, again)
        clock.advance(INTERVAL)
        tick(client, again)
        listed = agent_entry(client)
        state = tasks(client, "p-1")
        stub.release()

    gets = [method for method in rpc.methods() if method == "GetTask"]
    rights = [ok for _carried, ok in calls(stub)]
    assert state == {"task-1": "working"}
    if accepted:
        # Read on every tick of the new registry, with the token the agent takes.
        assert len(gets) == 3
        assert rights == [True, False, True, True]
        assert listed["state"] == "reachable"
    else:
        # Read once more, refused, and then not again.
        assert len(gets) == 2
        assert rights == [True, False, False]
        assert (listed["state"], listed["reason"]) == ("unreachable", REFUSED)
    log_holds_no_token_or_host(caplog)


# 3. The hand-off's own polling of an agent that does not stream.


class AsksForAnotherToken:
    """The stand-in's app, which asks for ``KEY`` once it has accepted a message."""

    def __init__(self, stub: StubAgent, methods: Methods) -> None:
        self.stub = stub
        self.methods = methods

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        start = len(self.methods.seen)
        await self.methods(scope, receive, send)
        if any(method == "SendMessage" for _p, method, _b in self.methods.seen[start:]):
            self.stub.token = KEY


def test_the_hand_off_s_polling_stops_at_a_refusal_and_leaves_the_task_pending(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(a2a_agents, "POLL_SECONDS", 0.05)
    stub = numbered(card=stub_card("stub", streaming=False), token=NEW_KEY)
    rpc = watched(stub)
    stub.app = AsksForAnotherToken(stub, rpc)
    model = ScriptedChatModel(script=[handoff("hold: report", "h1"), AIMessage(content="Held.")])
    # A call time limit long enough for many polls, had the polling gone on.
    made = remote_agent(make_a2a_app, model, stub, a2a_call_timeout_seconds=3.0)
    with TestClient(made.app) as client:
        events = run(client, "q-1", sse_events)
        state = tasks(client, "q-1")
        before = len(stub.record.headers)
        tick(client, made)
        after = len(stub.record.headers)
        listed = agent_entry(client)
        stub.release()

    (result,) = tool_results(events, "handoff_to_stub")
    # A hand-off that met the refusal is an error result in the service's words (FR-017,
    # contracts/agents-api.md); the task exists, and stays pending (review of request 3).
    assert result == f"Agent 'stub' refused the credential Freyja presented. {STAYS}"
    assert result != pending_text("stub", "task-1")
    assert events[-1] == ("end", {"status": "completed"})
    assert [m.text for m in stub.record.messages] == ["hold: report"]
    # The message, accepted, and one read of its task, refused; then nothing.
    assert rpc.methods() == ["SendMessage", "GetTask"]
    assert calls(stub) == [(True, True), (True, False)]
    assert state == {"task-1": "working"}
    assert after == before
    assert (listed["state"], listed["reason"]) == ("unreachable", REFUSED)
    assert len(refusal_lines(caplog, "task status", REFUSED)) == 1
    log_holds_no_token_or_host(caplog)


# 4. An agent that asks for a credential its card does not declare.


def test_an_agent_that_answers_401_to_a_card_that_asks_for_nothing_is_sent_no_token(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    stub = numbered(token=KEY, declare_token=False)
    # It takes every request until the task is pending, then asks for ``KEY``.
    stub.token = None
    rpc = watched(stub)
    model = ScriptedChatModel(
        script=[
            handoff("hold: report", "h1"),
            AIMessage(content="Held."),
            cancel("task-1", "x1"),
            AIMessage(content="Not canceled."),
            handoff("Hello.", "h2"),
            AIMessage(content="Not greeted."),
        ]
    )
    # Freyja holds the very token the agent asks for, and sends it nowhere.
    made = remote_agent(make_a2a_app, model, stub, token=KEY)
    with TestClient(made.app) as client:
        run(client, "u-1", sse_events)
        stub.token = KEY
        canceled = run(client, "u-1", sse_events, "Cancel it.")
        greeted = run(client, "u-1", sse_events, "Greet it.")
        clock.advance(INTERVAL)
        tick(client, made)
        listed = agent_entry(client)
        error = catalog_error(client)
        state = tasks(client, "u-1")
        stub.release()

    assert tool_results(canceled, "cancel_stub_task") == [
        "Agent 'stub' asks for a credential its card does not declare. The task stays pending."
    ]
    assert tool_results(greeted, "handoff_to_stub") == [
        "Agent 'stub' asks for a credential its card does not declare."
    ]
    # No request ever carried a header; each refused call was made once, and the worker
    # read nothing after the refusals.
    assert stub.record.headers and not any(c for _p, c in stub.record.headers)
    assert rpc.methods() == ["SendStreamingMessage", "CancelTask", "SendStreamingMessage"]
    assert [ok for _carried, ok in calls(stub)] == [False, False, False]
    assert [m.text for m in stub.record.messages] == ["hold: report"]
    assert stub.record.cancels == []
    assert state == {"task-1": "working"}
    assert (listed["credential"], listed["state"], listed["reason"]) == (
        "none",
        "unreachable",
        UNDECLARED,
    )
    assert error == UNDECLARED
    assert len(refusal_lines(caplog, "cancel", UNDECLARED)) == 1
    assert len(refusal_lines(caplog, "message", UNDECLARED)) == 1
    log_holds_no_token_or_host(caplog)


# 5. An agent that asks for a token while none is configured.


def test_an_agent_that_asks_for_a_token_with_none_configured_gets_only_card_requests(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    stub = make_stub("stub", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1"), AIMessage(content="Not sent.")])
    made = remote_agent(make_a2a_app, model, stub, token=None)
    seed_task(made, "stub", "task-1", thread="n-1")
    with TestClient(made.app) as client:
        events = run(client, "n-1", sse_events)
        for _ in range(3):
            clock.advance(INTERVAL)
            tick(client, made)
        state = tasks(client, "n-1")
        listed = agent_entry(client)
        error = catalog_error(client)
        clock.advance(MAX_AGE)
        tick(client, made)
        aged = tasks(client, "n-1")

    assert tool_results(events, "handoff_to_stub") == [f"Agent 'stub' cannot be used: {MISSING}"]
    assert stub.record.headers
    assert set(stub.record.headers) == {(CARD_PATH, False)}
    assert stub.record.messages == []
    assert state == {"task-1": "working"}
    assert aged == {"task-1": "given_up"}
    assert (listed["state"], listed["reason"], error) == ("unreachable", MISSING, MISSING)
    log_holds_no_token_or_host(caplog)


# 6. Each reason a card read can find, at the start and when it is found later.


class Through(StreamingASGITransport):
    """Hands every request to ``inner``, which a test may replace while the app runs."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        super().__init__(None)
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.inner.handle_async_request(request)


def self_signed(directory: Path) -> Path:
    """A certificate for the agent's host that no authority signed, with its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, REMOTE_HOST)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(REMOTE_HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    path = directory / "self-signed.pem"
    path.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return path


@contextlib.contextmanager
def tls_listener(certificate: Path) -> Iterator[int]:
    """A TLS listener on loopback, in a thread of its own so that it answers whichever loop
    the app runs in; yields its port. A handshake the client refuses ends the connection."""
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(certificate)
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen()
    server.settimeout(0.05)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                connection, _peer = server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            connection.settimeout(5)
            # A refused handshake raises ``ssl.SSLError``, which is an ``OSError``.
            with (
                connection,
                contextlib.suppress(OSError),
                context.wrap_socket(connection, server_side=True) as tls,
            ):
                tls.recv(1024)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield server.getsockname()[1]
    finally:
        stop.set()
        thread.join(timeout=5)
        server.close()


async def unresolvable(host: str, port: int) -> list[str]:
    raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")


def checked(
    reason: str, stack: contextlib.ExitStack, directory: Path
) -> tuple[CheckedTransport, Dialler]:
    """The remote agent's transport, through which a connection meets ``reason``, and the
    dialler behind it."""
    if reason == "host_forbidden":
        dialler = Dialler()
        resolve, _ = resolver(["127.0.0.1"])
    elif reason == "name_unresolved":
        dialler = Dialler()
        resolve = unresolvable
    else:
        port = stack.enter_context(tls_listener(self_signed(directory)))
        dialler = Dialler(port)
        resolve, _ = resolver([ALLOWED])
    return CheckedTransport(inner=dialler, resolve=resolve), dialler


def dialled_as_expected(reason: str, dialler: Dialler) -> None:
    if reason == "certificate":
        assert dialler.asked and set(dialler.asked) == {ALLOWED}
    else:
        assert dialler.asked == []


@pytest.mark.parametrize(
    "reason", ["card_needs_credential", "certificate", "host_forbidden", "name_unresolved"]
)
def test_each_reason_a_card_read_finds_is_listed_checked_given_and_warned_about(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    reason: str,
) -> None:
    sentence = REASONS[reason]
    model = ScriptedChatModel(script=[handoff("Hello.", "h1"), AIMessage(content="Not sent.")])
    dialler: Dialler | None = None
    with contextlib.ExitStack() as stack:
        stub = make_stub("stub", token=KEY, card_token=reason == "card_needs_credential")
        # Freyja holds the token the agent asks for; no reason lets it out.
        made = remote_agent(make_a2a_app, model, stub, token=KEY)
        if reason != "card_needs_credential":
            transport, dialler = checked(reason, stack, tmp_path)
            made.transports["stub"] = Through(transport)
        seed_task(made, "stub", "task-1", thread="k-1")
        with TestClient(made.app) as client:
            started = list(warned(caplog))
            listed = agent_entry(client)
            error = catalog_error(client)
            check = client.post("/agents/env.stub/check")
            events = run(client, "k-1", sse_events)
            tick(client, made)
            state = tasks(client, "k-1")

    assert f"Agent stub cannot be used: {sentence}" in started
    # The start's warning is the registry's, as for every reason a card read finds.
    assert f"Agent stub cannot be used: {sentence}" in [
        record.getMessage() for record in caplog.records if record.name == REGISTRY
    ]
    assert (listed["state"], listed["reason"]) == ("unreachable", sentence)
    assert error == sentence
    assert check.status_code == 200, check.text
    assert check.json()["usable"] is False
    assert (check.json()["reason"], check.json()["message"]) == (reason, sentence)
    assert tool_results(events, "handoff_to_stub") == [f"Agent 'stub' cannot be used: {sentence}"]
    assert events[-1] == ("end", {"status": "completed"})
    # Found again when it was used: by the hand-off, and by the worker for its pending task.
    later = warned(caplog)[len(started) :]
    assert f"Agent stub: Agent 'stub' cannot be used: {sentence}" in later
    assert any(
        line.startswith(f"Agent stub cannot be used: {sentence} 1 pending task(s)")
        for line in later
    )
    assert state == {"task-1": "working"}
    assert stub.record.messages == []
    if dialler is None:
        # The card's request was refused without the token, which it never carries.
        assert stub.record.headers
        assert set(stub.record.headers) == {(CARD_PATH, False)}
    else:
        assert stub.record.headers == []
        dialled_as_expected(reason, dialler)
    for given in (listed["reason"], error, check.json()["message"]):
        assert given is not None
        a_reason_in_the_service_s_words(given)
    log_holds_no_token_or_host(caplog)


@pytest.mark.parametrize("reason", ["certificate", "host_forbidden", "name_unresolved"])
def test_a_connection_reason_found_on_a_call_is_given_listed_and_warned_about(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    reason: str,
) -> None:
    sentence = REASONS[reason]
    stub = make_stub("stub", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", "h1"), AIMessage(content="Not sent.")])
    made = remote_agent(make_a2a_app, model, stub, token=KEY)
    # The agent is reached at the start, and its card is read.
    through = Through(StreamingASGITransport(stub.app))
    made.transports["stub"] = through
    with contextlib.ExitStack() as stack, TestClient(made.app) as client:
        assert agent_entry(client)["state"] == "reachable"
        started = list(warned(caplog))
        # From now on, a connection to it meets the reason.
        transport, dialler = checked(reason, stack, tmp_path)
        through.inner = transport
        events = run(client, "f-1", sse_events)
        listed = agent_entry(client)
        error = catalog_error(client)

    assert tool_results(events, "handoff_to_stub") == [
        f"Agent 'stub' could not be reached: {sentence}"
    ]
    assert events[-1] == ("end", {"status": "completed"})
    assert stub.record.messages == []
    assert (listed["state"], listed["reason"]) == ("unreachable", sentence)
    assert error == sentence
    dialled_as_expected(reason, dialler)
    later = warned(caplog)[len(started) :]
    assert f"Agent stub: Agent 'stub' could not be reached: {sentence}" in later
    a_reason_in_the_service_s_words(listed["reason"])
    log_holds_no_token_or_host(caplog)


# The review of request 3 (T059): each finding's test, shown failing without its fix.


def refusal_of(status: int = 401) -> A2AClientError:
    """What the SDK's client raises for a request the agent answered with ``status``."""
    request = httpx.Request("POST", f"{REMOTE_URL}/")
    response = httpx.Response(status, request=request)
    try:
        with handle_http_exceptions():
            response.raise_for_status()
    except A2AClientError as error:
        return error
    raise AssertionError("the SDK raised nothing")


def bare_link() -> a2a_agents.AgentLink:
    """A link whose client a test hands it, connected as a read card would leave it."""
    link = a2a_agents.AgentLink(
        "stub",
        A2aAgentConfig(url="http://127.0.0.1:9998"),
        transport=lambda _name, _url: httpx.MockTransport(lambda _request: httpx.Response(500)),
        call_timeout=5,
    )
    link.connected, link.streaming, link.presents = True, True, True
    return link


class HeldStream:
    """A client whose message is acknowledged at once and whose stream ends when released."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        # Set once the caller asked for the next event, so it has taken in the first.
        self.taken = asyncio.Event()

    async def send_message(self, request: object) -> AsyncIterator[StreamResponse]:
        del request
        working = TaskStatus(state=TaskState.TASK_STATE_WORKING)
        yield StreamResponse(task=Task(id="t1", context_id="c1", status=working))
        self.taken.set()
        await self.release.wait()
        done = TaskStatus(state=TaskState.TASK_STATE_COMPLETED)
        yield StreamResponse(task=Task(id="t1", context_id="c1", status=done))


def message() -> Message:
    return Message(message_id="m-1", role=Role.ROLE_USER, parts=[Part(text="hi")])


async def test_a_refusal_met_after_a_message_was_accepted_stands_when_its_call_ends() -> None:
    """Finding 1: the acknowledgment lifts a refusal that stood before it, and only that one;
    the end of its call lifts nothing."""
    link = bare_link()
    held = HeldStream()
    link.client = cast(Any, held)
    try:
        send = asyncio.create_task(a2a_agents.send_message(link, message(), lambda *_: None))
        await held.taken.wait()
        # The worker's check of another task is refused while the stream is open.
        link.failed_call(refusal_of(), request="task status", presented=True)
        assert link.refused
        held.release.set()
        outcome = await send
        assert outcome.acknowledged
        assert link.refused
        assert (link.reachable, link.error) == (False, REFUSED)
    finally:
        link.client = None
        await link.close()


async def test_an_accepted_message_lifts_a_refusal_that_stood_before_it() -> None:
    link = bare_link()
    held = HeldStream()
    held.release.set()
    link.client = cast(Any, held)
    try:
        link.failed_call(refusal_of(403), request="task status", presented=True)
        assert link.refused
        outcome = await a2a_agents.send_message(link, message(), lambda *_: None)
        assert outcome.acknowledged
        assert not link.refused
        assert (link.reachable, link.error) == (True, None)
    finally:
        link.client = None
        await link.close()


def test_a_request_that_succeeds_does_not_list_a_refused_agent_as_reachable() -> None:
    """Finding 2: a cancel the agent accepts, or a task's status it gives, is no event of
    FR-017's: the refusal is still listed while the worker keeps to it."""
    link = bare_link()
    link.failed_call(refusal_of(), request="task status", presented=True)
    link.mark(True)
    assert link.refused
    assert (link.reachable, link.error, link.problem) == (
        False,
        REFUSED,
        Refusal.of("credential_refused"),
    )
    # Another failure meanwhile, then a success: still the refusal.
    link.mark(False, "it did not answer within 5 seconds")
    link.mark(True)
    assert (link.reachable, link.error) == (False, REFUSED)
    link.accepted()
    link.mark(True)
    assert (link.reachable, link.error) == (True, None)


class Canceling:
    """A client whose cancel is refused after a reading gave the link another client."""

    def __init__(self, link: a2a_agents.AgentLink) -> None:
        self.link = link

    async def cancel_task(self, request: object) -> Task:
        del request
        self.link.presents = False  # a card read meanwhile asks for nothing now
        raise refusal_of()


async def test_a_refused_cancel_is_classified_by_the_client_it_went_with() -> None:
    """Finding 4: the cancel carried the token, so its 401 is the token's refusal, whatever
    a reading meanwhile found."""
    link = bare_link()
    link.client = cast(Any, Canceling(link))
    task = cast(Any, SimpleNamespace(task_id="t1", agent="stub"))
    try:
        result, ok = await a2a_tools._cancel(link, cast(Any, None), task)
    finally:
        link.client = None
        await link.close()
    assert (result, ok) == (f"Agent 'stub' refused the credential Freyja presented. {STAYS}", False)
    assert link.problem == Refusal.of("credential_refused")


async def test_a_round_reads_one_task_until_a_request_was_made() -> None:
    """Finding 5: a task the round no longer needs to read is passed over, and the next is
    read alone; once it is refused, no other is read."""
    link = bare_link()
    asked: list[str] = []

    async def check(task: Any, _link: Any) -> bool:
        asked.append(task.task_id)
        if task.task_id == "gone":
            return False
        link.failed_call(refusal_of(), request="task status", presented=True)
        return True

    worker = DelegationWorker.__new__(DelegationWorker)
    worker._check = check  # pyright: ignore[reportAttributeAccessIssue] - a stand-in for the read
    tasks = [cast(Any, SimpleNamespace(task_id=name)) for name in ("gone", "one", "two", "three")]
    try:
        await worker._check_all(link, tasks)  # pyright: ignore[reportPrivateUsage] - the round's own step
    finally:
        await link.close()
    assert asked == ["gone", "one"]


@pytest.mark.parametrize(
    ("before", "stays"),
    [
        pytest.param("input_required", True, id="pending"),
        pytest.param("working", True, id="working"),
        pytest.param("given_up", False, id="given-up"),
        pytest.param("completed", False, id="ended"),
        pytest.param(None, False, id="hand-off"),
    ],
)
async def test_a_refused_answer_says_the_task_stays_pending_only_while_it_is(
    before: str | None, stays: bool
) -> None:
    """Finding 6."""
    link = bare_link()
    outcome = a2a_agents.SendOutcome(refusal=Refusal.of("credential_refused"), error=REFUSED)
    try:
        result, ok = await a2a_tools._record(  # pyright: ignore[reportPrivateUsage] - the recording itself
            link, cast(Any, None), "thread", "hi", outcome, before
        )
    finally:
        await link.close()
    expected = "Agent 'stub' refused the credential Freyja presented."
    assert (result, ok) == ((f"{expected} {STAYS}" if stays else expected), False)
