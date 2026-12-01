"""What the proofs that nothing secret gets out share (features 004, 005, 006, and 007).

`tests/test_llm_secrets_nowhere.py` searches for a recognizable API key (004 FR-020, FR-021),
`tests/test_agents_address_nowhere.py` for a recognizable agent address (005 FR-028), and
`tests/test_thread_index_nowhere.py` for both in what the index of threads and the console's
runs return (007 FR-025). Each drives the service, keeps everything it gave back with `Seen`,
reads what the checkpointer holds with `kept`, and searches all of it, and what was logged,
with `no_key` and `no_address`.

Feature 006 adds `tests/test_agent_tokens_nowhere.py`, for agents' tokens, and the drive the
token proof and the address proof both search (`drive_everything`, tasks T080 and T081), with
the levels every proof is run at (`LEVELS`) and the logging that lowers Freyja's own loggers
once the app has started (`logging_at`).
"""

import contextlib
import itertools
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from freyja_agent.delegates.a2a_agents import state_name
from freyja_agent.delegates.addresses import AGENT_WITHHELD, TOKENS
from tests.a2a_requests import ended, rpc, sending
from tests.a2a_stub import StubAgent, make_stub, stub_card
from tests.conftest import TEST_SECRET, ServerApp, holds_port
from tests.fakes import FailingChatModel, ScriptedChatModel
from tests.telemetry_capture import Captured

# Nothing else in the suite holds this text, so finding any of it means a key got out.
KEY = "sk-recognizable-key-0001"
NEW_KEY = "sk-recognizable-other-0002"
MARK = "recognizable"
ENV_KEY = "sk-environment-secret-9f2c"
ENV_MARK = "environment-secret"
BASE_URL = "http://127.0.0.1:9997/v1"


class LeakyModel(ScriptedChatModel):
    """A model whose provider repeats the key in every error, until it is ``healed``."""

    healed: bool = False

    def _generate(
        self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> Any:
        if not self.healed:
            self.calls += 1
            raise RuntimeError(f"401: Incorrect API key provided: {KEY}. Check {KEY}!")
        return super()._generate(messages, stop, run_manager, **kwargs)


class Seen:
    """Everything the service gave back, kept as text to be searched."""

    def __init__(self, client: TestClient, sse_events: Any) -> None:
        self.client = client
        self.sse_events = sse_events
        self.texts: list[str] = []

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        self.texts.append(f"{method} {path} -> {response.status_code} {response.text}")
        return response

    def stream(self, path: str, body: dict[str, Any], **params: Any) -> list[tuple[str, Any]]:
        with self.client.stream("POST", path, json=body, params=params) as response:
            assert response.status_code == 200, response.read()
            lines = list(response.iter_lines())
        # The stream as it went over the wire, every event of it.
        self.texts.append(f"POST {path} stream\\n" + "\\n".join(lines))
        return self.sse_events(iter(lines))

    def state(self, thread: str) -> dict[str, Any]:
        return self.call("GET", f"/threads/{thread}/state").json()


def kept(saver: Any) -> list[str]:
    """Everything the in-memory checkpointer holds, as text: checkpoints, blobs, and the writes
    of each step, a failed step's error among them."""
    texts: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, bytes | bytearray):
            texts.append(bytes(value).decode("latin-1"))
        elif isinstance(value, str):
            texts.append(value)
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(key)
                walk(item)
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item)

    for part in (saver.storage, saver.blobs, saver.writes):
        walk(part)
    return texts


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every line the service logged during the test, formatted as a handler writes it."""
    return [caplog.handler.format(record) for record in caplog.records]


def profile(**values: Any) -> dict[str, Any]:
    """The body of an LLM profile that holds ``KEY``."""
    return {
        "name": "Stub",
        "provider": "openai",
        "model": "saved-model",
        "base_url": BASE_URL,
        "api_key": KEY,
        "responses_api": False,
        **values,
    }


def no_key(texts: list[str], *marks: str) -> None:
    """Fail when any of ``marks``, the recognizable part of a key, is in any of ``texts``."""
    for text in texts:
        for mark in marks:
            assert mark not in text, f"{mark!r} found in: {text[:300]}"


def found(text: str, port: int) -> bool:
    """Whether ``text`` holds an address at ``port``: the port as a number of its own, or
    after a colon, which is how every form of an address holds it (005 FR-028)."""
    return holds_port(text, port) or f":{port}" in text


def no_address(texts: list[str], *ports: int) -> None:
    """Fail when an address at any of ``ports`` is in any of ``texts``."""
    for text in texts:
        for port in ports:
            assert not found(text, port), f"{port} found in: {text[:400]}"


def holds_host(text: str, host: str) -> bool:
    """Whether ``text`` holds ``host`` as a whole name, in any case: not inside a longer name
    or word, as ``holds_port`` finds a port as a number of its own (feature 006, FR-023)."""
    return (
        re.search(
            rf"(?<![A-Za-z0-9.\-]){re.escape(host)}(?![A-Za-z0-9\-]|\.[A-Za-z0-9])",
            text,
            re.IGNORECASE,
        )
        is not None
    )


def no_host(texts: list[str], *hosts: str) -> None:
    """Fail when any of ``hosts`` is in any of ``texts`` as a whole name."""
    for text in texts:
        for host in hosts:
            assert not holds_host(text, host), f"{host} found in: {text[:400]}"


def strings(value: Any, *, but: str | None = None) -> list[str]:
    """Every text in a JSON value, keys included, leaving out what is under the key ``but``."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            text
            for key, item in value.items()
            if key != but
            for text in (key, *strings(item, but=but))
        ]
    if isinstance(value, list):
        return [text for item in value for text in strings(item, but=but)]
    return [json.dumps(value)]


def addresses(value: Any) -> list[str]:
    """Every ``url`` of an Agents answer that holds one."""
    if isinstance(value, dict):
        own = [value["url"]] if isinstance(value.get("url"), str) else []
        return own + [text for item in value.values() for text in addresses(item)]
    if isinstance(value, list):
        return [text for item in value for text in addresses(item)]
    return []


# Feature 006 (T080, T081): one drive through everything the feature opened, searched by the
# token proof for the tokens and by the address proof for the addresses and the host.

# The levels every proof is run at (T083).
LEVELS = [pytest.param(logging.DEBUG, id="debug"), pytest.param(logging.INFO, id="info")]


@contextlib.contextmanager
def logging_at(caplog: pytest.LogCaptureFixture, level: int) -> Iterator[None]:
    """Freyja's own loggers at ``level``, entered once the app has started: its startup raises
    them to INFO (``configure_logging``), so lowered before, a debug line of Freyja's would
    never be made and a search could not find it."""
    with caplog.at_level(level), caplog.at_level(level, logger="freyja_agent"):
        yield


class Written(logging.Handler):
    """Every record formatted when it is emitted, as a deployment's handler writes it."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


# The logger of the A2A SDK's server, which in these proofs is the stand-ins' alone.
STAND_IN_SERVER = "a2a.server"


def logged_by_the_service(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every record kept, formatted now as ``logged`` formats it, but the stand-ins' servers'.

    The stand-in's own server logs, under ``a2a.server``, an event object it goes on changing
    after the record was made, which a line formatted now would show as it became: those
    records are searched as they were written (``Written``)."""
    return [
        caplog.handler.format(record)
        for record in caplog.records
        if not record.name.startswith(STAND_IN_SERVER)
    ]


def finished(client: TestClient, agent: StubAgent, task_id: str) -> None:
    """Wait until the stand-in has ended the task, read without a request."""
    deadline = time.monotonic() + 5
    while True:
        task = client.portal.call(agent.task, task_id)
        if task is not None and state_name(task.status.state) == "completed":
            return
        assert time.monotonic() < deadline, f"task {task_id} did not complete"
        time.sleep(0.02)


# The recognizable host, where the deployment lists three ports for agents and not a fourth.
DRIVE_HOST = "remote-agents.example"
DRIVE_DESK_PORT = 9801
DRIVE_HELPER_PORT = 9802
DRIVE_MOVED_PORT = 9803
DRIVE_UNLISTED_PORT = 9804
DRIVE_PORTS = (DRIVE_DESK_PORT, DRIVE_HELPER_PORT, DRIVE_MOVED_PORT, DRIVE_UNLISTED_PORT)
DRIVE_DESK_URL = f"https://{DRIVE_HOST}:{DRIVE_DESK_PORT}"
DRIVE_HELPER_URL = f"https://{DRIVE_HOST}:{DRIVE_HELPER_PORT}"
DRIVE_MOVED_URL = f"https://{DRIVE_HOST}:{DRIVE_MOVED_PORT}"
DRIVE_UNLISTED_URL = f"https://{DRIVE_HOST}:{DRIVE_UNLISTED_PORT}"
# A named caller's token (feature 009), of the shape .gitleaks.toml lets through. An agent's
# token may not equal it.
CALLER_KEY = "sk-recognizable-key-0003"
# What a stand-in's words become once the service took the token it repeated out of them.
REPEATED = f"Token: {AGENT_WITHHELD}"
# A call time limit that leaves a ``hold`` task pending, and the worker's interval.
DRIVE_LIMIT = 0.3
DRIVE_INTERVAL = 10.0
# The threads of the drive, the caller's apart, which is named by the service.
DRIVE_THREADS = ("t-1", "t-2", "t-3", "t-4", "t-5", "t-6", "t-7")
ANOTHER_ORIGIN = {"Sec-Fetch-Site": "cross-site"}


def _handoff(agent: str, message: str, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": f"handoff_to_{agent}", "args": {"message": message}}],
    )


def tool_results(events: list[tuple[str, Any]], name: str) -> list[str]:
    """The content of every result of the tool ``name`` in a run's debug events."""
    return [
        message["content"]
        for kind, data in events
        if kind == "update" and data["node"] == "tools"
        for message in data["data"].get("messages", [])
        if message["type"] == "tool" and message["name"] == name
    ]


@dataclass
class Drove:
    """What ``drive_everything`` did and everything the service gave back, kept, and logged."""

    made: ServerApp
    desk: StubAgent
    helper: StubAgent
    moved: StubAgent
    captured: Captured
    # Every answer and stream outside the Agents section, the A2A routes' included.
    seen: Seen
    # The Agents section's answers that succeeded, as JSON, and its refusals, as text.
    answers: list[Any] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)
    # Each run's events, by thread, with the console run's and the caller's.
    events: dict[str, list[tuple[str, Any]]] = field(default_factory=dict)
    # The progress of the pending task as the hand-off saw it, and as the worker learned it.
    progress: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)
    caller_thread: str = ""
    caller_task: Any = None
    # What the checkpointer keeps, and the rows of the stores: agent tasks, saved agents, and
    # received tasks.
    in_threads: list[str] = field(default_factory=list)
    rows: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)
    logged: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def drive_everything(
    make_a2a_server_app: Callable[..., ServerApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: Any,
    level: int,
    *,
    watching: Callable[[TestClient], None] | None = None,
) -> Drove:
    """Drive every route of the Agents section, and runs of every kind, with an environment
    agent holding ``KEY`` and a saved agent holding ``NEW_KEY``, both at ``DRIVE_HOST``, and a
    named caller holding ``CALLER_KEY`` (feature 006, T080, T081).

    Both stand-ins repeat the token they receive in every reply, in the first working status
    of every task, and in the failure of a ``fail`` task. Telemetry is on. What is driven:

    - the list, and refused adds (no token for a card that asks for one, tokens that break
      the rule, a caller's token, a name that is taken, a port the deployment does not list,
      another origin's page), then the add with ``NEW_KEY``;
    - a check of each agent, the agents' mode, and refused changes (an earlier version, a
      token that breaks the rule, a caller's token, the environment agent, another origin);
    - a run that completes with the saved agent, one left paused on the environment agent,
      and one approved that completes;
    - a change of the token to ``KEY``, and a console run with the saved agent;
    - a removal of the token, the token entered again, a move with it, and the list;
    - a caller's thread (feature 009), sent with the caller's token in its message, whose
      hand-off to the moved agent completes, and its task read back;
    - a hand-off whose task fails with the token in its failure, in a run that then fails;
    - a task kept pending, whose progress holds the token, checked by the worker and
      delivered;
    - the environment agent refusing its token, and a check after it;
    - the list of threads and each row and state, refused removals, the removal, the list,
      and the catalog.

    ``watching`` is given the client as soon as the app has started, before any request."""
    desk_numbers = itertools.count(1)
    helper_numbers = itertools.count(1)
    desk = make_stub(
        "desk", token=KEY, repeat_token=True, task_ids=lambda: f"desk-{next(desk_numbers)}"
    )
    helper = make_stub(
        "helper",
        # A card that repeats the token the agent is saved with (convergence, T102).
        card=stub_card("helper", description=f"The helper; its token is {NEW_KEY}."),
        token=NEW_KEY,
        repeat_token=True,
        task_ids=lambda: f"helper-{next(helper_numbers)}",
    )
    moved = make_stub(
        "helper",
        token=NEW_KEY,
        repeat_token=True,
        task_ids=lambda: f"moved-{next(helper_numbers)}",
    )
    model = FailingChatModel(
        script=[
            _handoff("helper", "With the saved token.", "h1"),
            AIMessage(content="Done."),
            _handoff("desk", "Left waiting.", "h2"),
            _handoff("desk", "With the environment's token.", "h3"),
            AIMessage(content="Done."),
            _handoff("helper", "From the console.", "h4"),
            AIMessage(content="Done."),
            _handoff("helper", "For the caller.", "h5"),
            AIMessage(content="Handed over."),
            _handoff("desk", "fail: now", "h6"),
            # The eleventh call fails: the run that handed over the failing task ends in error.
            _handoff("desk", "hold: report", "h7"),
            AIMessage(content="Pending."),
            # The run that delivers the pending task's outcome.
            AIMessage(content="Delivered."),
            _handoff("desk", "Once more.", "h8"),
            AIMessage(content="Refused."),
        ],
        fail_on_call=11,
        error="The provider is unavailable.",
    )
    captured = Captured()
    made = make_a2a_server_app(
        model,
        agents={"desk": {"url": DRIVE_DESK_URL, "token": KEY, "read_only": False}},
        stubs={"desk": desk},
        a2a_agent_hosts=[
            f"{DRIVE_HOST}:{port}"
            for port in (DRIVE_DESK_PORT, DRIVE_HELPER_PORT, DRIVE_MOVED_PORT)
        ],
        a2a_server_callers={"alpha": {"token": CALLER_KEY}},
        a2a_server_wait_seconds=0,
        a2a_call_timeout_seconds=DRIVE_LIMIT,
        a2a_poll_interval_seconds=DRIVE_INTERVAL,
        secret_key=TEST_SECRET,
        telemetry=captured.telemetry,
    )
    made.a2a.add_stub(DRIVE_HELPER_URL, helper)
    made.a2a.add_stub(DRIVE_MOVED_URL, moved)
    by_the_caller = {"A2A-Version": "1.0", "Authorization": f"Bearer {CALLER_KEY}"}

    written = Written()
    logging.getLogger().addHandler(written)
    TOKENS.set((), group="agents")
    try:
        with (
            caplog.at_level(level),
            TestClient(made.app) as client,
            logging_at(caplog, level),
        ):
            if watching is not None:
                watching(client)
            seen = Seen(client, sse_events)
            drove = Drove(made, desk, helper, moved, captured, seen)

            def agents(method: str, path: str = "/agents", **kwargs: Any) -> Any:
                response = client.request(method, path, **kwargs)
                if response.is_success:
                    drove.answers.append(response.json())
                else:
                    drove.refusals.append(
                        f"{method} {path} -> {response.status_code} {response.text}"
                    )
                return response

            def run(thread: str, message: str, kind: str = "runs") -> list[tuple[str, Any]]:
                events = seen.stream(
                    f"/threads/{thread}/{kind}", {"message": message}, debug="true"
                )
                drove.events[thread] = events
                return events

            def approve(thread: str) -> list[tuple[str, Any]]:
                kind, pause = drove.events[thread][-1]
                assert kind == "interrupt", drove.events[thread][-1]
                body = {"interrupt_id": pause["interrupt_id"], "decisions": [{"type": "approve"}]}
                events = seen.stream(f"/threads/{thread}/resume", body, debug="true")
                drove.events[thread] = drove.events[thread] + events
                return events

            def code(response: Any) -> str:
                return response.json()["detail"]["code"]

            # The list, and the adds refused before anything is saved.
            agents("GET")
            new = {"name": "helper", "url": DRIVE_HELPER_URL, "approval": "none"}
            assert agents("POST", json=new).status_code == 409
            for broken in (NEW_KEY[:15], NEW_KEY.replace("-", " "), (NEW_KEY * 200)[:4097]):
                assert agents("POST", json={**new, "token": broken}).status_code == 422
            assert code(agents("POST", json={**new, "token": CALLER_KEY})) == "token_not_allowed"
            taken = {**new, "name": "desk", "token": NEW_KEY}
            assert code(agents("POST", json=taken)) == "name_taken"
            unlisted = {**new, "url": DRIVE_UNLISTED_URL, "token": NEW_KEY}
            assert agents("POST", json=unlisted).status_code == 422
            elsewhere = agents("POST", json={**new, "token": NEW_KEY}, headers=ANOTHER_ORIGIN)
            assert code(elsewhere) == "other_origin"
            added = agents("POST", json={**new, "token": NEW_KEY})
            assert added.status_code == 201, added.text
            helper_id = added.json()["id"]
            path = f"/agents/{helper_id}"
            # The card's details the store keeps of it, which the hint is not part of
            # (convergence, T102).
            saved = client.portal.call(made.a2a.saved_agents.list_agents)
            drove.rows.append(repr([record.card for record in saved]))

            # A check of each, the mode, and the changes refused.
            drove.checks["helper"] = agents("POST", f"{path}/check").json()
            drove.checks["desk"] = agents("POST", "/agents/env.desk/check").json()
            assert agents("PUT", "/agents/mode", json={"mode": "auto"}).status_code == 200
            assert code(agents("PATCH", path, json={"version": 9, "token": KEY})) == (
                "agent_changed"
            )
            broken_change = {"version": 1, "token": KEY.replace("-", " ")}
            assert agents("PATCH", path, json=broken_change).status_code == 422
            callers = {"version": 1, "token": CALLER_KEY}
            assert code(agents("PATCH", path, json=callers)) == "token_not_allowed"
            desk_change = {"version": 1, "token": NEW_KEY}
            assert agents("PATCH", "/agents/env.desk", json=desk_change).status_code == 409
            other = agents("PATCH", path, json={"version": 1, "token": KEY}, headers=ANOTHER_ORIGIN)
            assert code(other) == "other_origin"

            # A run that completes with the saved agent, which needs no approval.
            assert run("t-1", "Ask the helper.")[-1] == ("end", {"status": "completed"})
            # A run left paused on the environment agent, and one approved.
            assert run("t-2", "Ask the desk.")[-1][0] == "interrupt"
            run("t-3", "Ask the desk again.")
            assert approve("t-3")[-1] == ("end", {"status": "completed"})

            # A change of the token, and a console run with the agent.
            assert agents("PATCH", path, json={"version": 1, "token": KEY}).status_code == 200
            helper.token = KEY
            console = run("t-4", "From the console.", "runs/unattended")
            assert console[-1] == ("end", {"status": "completed"})

            # The token removed, entered again, and moved with the agent.
            for body in (
                {"version": 2, "token": None},
                {"version": 3, "token": NEW_KEY},
                {"version": 4, "url": DRIVE_MOVED_URL, "token": NEW_KEY},
            ):
                changed = agents("PATCH", path, json=body)
                assert changed.status_code == 200, changed.text
            agents("GET")

            # A caller's thread, with the caller's token in its message.
            message = sending(f"Ask the helper. My token is {CALLER_KEY}.", contextId="c-9")
            sent = rpc(client, "SendMessage", message, by_the_caller)
            seen.texts.append(f"POST /a2a -> {sent.status_code} {sent.text}")
            task_id = sent.json()["result"]["task"]["id"]
            drove.caller_task = ended(client, made, task_id)
            got = rpc(client, "GetTask", {"id": task_id}, by_the_caller)
            seen.texts.append(f"POST /a2a -> {got.status_code} {got.text}")
            drove.caller_thread = drove.caller_task.thread_id

            # A task that fails with the token in its failure, in a run that then fails.
            run("t-5", "Fail.")
            assert approve("t-5")[-1][0] == "error"

            # A task kept pending; its progress repeats the token, then holds it again.
            run("t-6", "Report.")
            assert approve("t-6")[-1] == ("end", {"status": "completed"})
            (started,) = seen.state("t-6")["agent_tasks"]
            drove.progress.append(started["progress"]["text"])
            desk.report(f"Half done. Token: {KEY}")
            clock.advance(DRIVE_INTERVAL)
            assert made.runtime.worker is not None
            client.portal.call(made.runtime.worker.tick)
            (checked,) = seen.state("t-6")["agent_tasks"]
            drove.progress.append(checked["progress"]["text"])
            drove.rows += [
                repr(client.portal.call(made.a2a.store.list_tasks, t)) for t in DRIVE_THREADS
            ]
            desk.release()
            finished(client, desk, started["task_id"])
            clock.advance(DRIVE_INTERVAL)
            client.portal.call(made.runtime.worker.tick)

            # The environment agent refuses its token, and is checked.
            desk.token = NEW_KEY
            run("t-7", "Ask the desk once more.")
            assert approve("t-7")[-1] == ("end", {"status": "completed"})
            drove.checks["refused"] = agents("POST", "/agents/env.desk/check").json()

            # The list of threads, each row, and each state.
            threads = (*DRIVE_THREADS, drove.caller_thread)
            listed = seen.call("GET", "/threads")
            assert listed.status_code == 200, listed.text
            for thread in threads:
                assert seen.call("GET", f"/threads/{thread}").status_code == 200
                seen.state(thread)

            # The removals refused, the removal, the list, and the catalog.
            removal = {"params": {"version": 1}}
            assert code(agents("DELETE", path, **removal)) == "agent_changed"
            assert code(agents("DELETE", "/agents/env.desk", **removal)) == "agent_read_only"
            gone = {"params": {"version": 5}, "headers": ANOTHER_ORIGIN}
            assert code(agents("DELETE", path, **gone)) == "other_origin"
            assert agents("DELETE", path, params={"version": 5}).status_code == 200
            agents("GET")
            seen.call("GET", "/tools")
            seen.call("GET", "/healthz")

            drove.rows += [repr(client.portal.call(made.a2a.store.list_tasks, t)) for t in threads]
            drove.rows.append(repr(client.portal.call(made.a2a.saved_agents.list_agents)))
            drove.rows.append(repr(vars(made.received)))
            drove.in_threads = kept(made.runtime.agent.checkpointer)
    finally:
        logging.getLogger().removeHandler(written)
        TOKENS.set((), group="agents")
    drove.written = written.lines
    drove.logged = logged_by_the_service(caplog)
    drove.messages = [record.getMessage() for record in caplog.records]
    return drove
