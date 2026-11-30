"""Feature 006, FR-020, FR-021, SC-005: an agent's token appears nowhere (tasks T029).

Built like the other proofs that nothing secret gets out (``tests/nowhere.py``). An
environment agent holds ``KEY`` at a remote host the deployment lists, and its stand-in
repeats the token it receives in every reply, in the first working status of every task,
and in the failure of a ``fail`` task. Telemetry is on, with the in-memory capture.

What is driven: a hand-off that completes, one left paused, one whose task fails in a run
that then fails, a console run (feature 007) with a hand-off, and a task kept pending with
progress that holds the token (feature 008), checked by the worker and delivered. Then every
answer, every stream, what the checkpointer keeps, the agent task rows and their progress,
the list of threads and each row, every span and metric, and every line logged at DEBUG are
searched for the token. Its last four characters appear in ``token_hint`` and nowhere else.

The last test is the cut of a progress text (FR-021): a token across position 2,000 leaves
no part of itself, since it is taken out before the text is cut.
"""

import itertools
import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from freyja_agent.delegates.a2a_agents import PROGRESS_LIMIT, kept_progress, state_name
from freyja_agent.delegates.addresses import AGENT_WITHHELD, TOKENS
from freyja_agent.delegates.agent_transport import CheckedTransport
from tests.a2a_stub import StubAgent, make_stub
from tests.conftest import TEST_SECRET, A2aApp, holds_port
from tests.fakes import FailingChatModel, FakeClock, ScriptedChatModel
from tests.nowhere import KEY, MARK, NEW_KEY, Seen, kept, no_key, strings
from tests.telemetry_capture import Captured
from tests.test_agent_refusals import Through
from tests.test_agent_transport import Dialler, resolver

HOST = "remote-agents.example"
URL = f"https://{HOST}:9443"
HINT = KEY[-4:]
# A call time limit that makes a ``hold`` task pending, and the worker's interval.
LIMIT = 0.3
INTERVAL = 10.0
REPEATED = f"Token: {AGENT_WITHHELD}"
# The logger of the A2A SDK's server, which here is the stand-in's alone.
STAND_IN_SERVER = "a2a.server"


@pytest.fixture(autouse=True)
def forget_agent_tokens() -> Iterator[None]:
    """The registry adds an environment agent's token to the process's scrubber for good;
    each test here starts and ends without one."""
    TOKENS.set((), group="agents")
    yield
    TOKENS.set((), group="agents")


def handoff(message: str, call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": "handoff_to_stub", "args": {"message": message}}],
    )


def approve(seen: Seen, path: str, events: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    kind, pause = events[-1]
    assert kind == "interrupt", events[-1]
    body = {"interrupt_id": pause["interrupt_id"], "decisions": [{"type": "approve"}]}
    return seen.stream(path, body, debug="true")


def tool_results(events: list[tuple[str, Any]], name: str) -> list[str]:
    return [
        message["content"]
        for kind, data in events
        if kind == "update" and data["node"] == "tools"
        for message in data["data"].get("messages", [])
        if message["type"] == "tool" and message["name"] == name
    ]


class Written(logging.Handler):
    """Every record formatted when it is emitted, as a deployment's handler writes it."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def logged_by_the_service(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every record kept, formatted now as ``logged`` formats it, but the stand-in's
    server's."""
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


def no_hint(texts: list[str]) -> None:
    """Fail when the token's last four characters stand as a number of their own anywhere."""
    for text in texts:
        assert not holds_port(text, HINT), f"{HINT!r} found in: {text[:300]}"


def test_an_agent_s_token_is_in_nothing_the_service_returns_streams_keeps_sends_or_logs(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    clock: FakeClock,
) -> None:
    numbers = itertools.count(1)
    agent = make_stub(
        "stub", token=KEY, repeat_token=True, task_ids=lambda: f"task-{next(numbers)}"
    )
    model = FailingChatModel(
        script=[
            handoff("Greet the desk.", "h1"),
            AIMessage(content="Handed over."),
            handoff("Left waiting.", "h2"),
            handoff("fail: now", "h3"),
            # The fifth call fails: the run that handed over the failing task ends in error.
            handoff("Console greeting.", "h4"),
            AIMessage(content="Console done."),
            handoff("hold: report", "h5"),
            AIMessage(content="Pending."),
        ],
        fail_on_call=5,
        error="The provider is unavailable.",
        final_text="Delivered.",
    )
    captured = Captured()
    made = make_a2a_app(
        model,
        {"stub": {"url": URL, "token": KEY, "read_only": False}},
        stubs={"stub": agent},
        a2a_agent_hosts=[f"{HOST}:9443"],
        a2a_call_timeout_seconds=LIMIT,
        a2a_poll_interval_seconds=INTERVAL,
        telemetry=captured.telemetry,
    )
    assert made.settings.a2a_server is False
    threads = ("n-done", "n-paused", "n-failed", "c-1", "n-pending")

    written = Written()
    logging.getLogger().addHandler(written)
    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        seen.call("GET", "/tools")
        seen.call("GET", "/healthz")

        # A run that completes: a hand-off, approved, whose reply repeats the token.
        done = approve(
            seen,
            "/threads/n-done/resume",
            seen.stream("/threads/n-done/runs", {"message": "Greet."}, debug="true"),
        )
        assert done[-1] == ("end", {"status": "completed"})
        seen.state("n-done")

        # A run left paused on a hand-off.
        paused = seen.stream("/threads/n-paused/runs", {"message": "Wait."}, debug="true")
        assert paused[-1][0] == "interrupt"
        seen.state("n-paused")

        # A hand-off whose task fails with the token in its failure, in a run that fails.
        failed = approve(
            seen,
            "/threads/n-failed/resume",
            seen.stream("/threads/n-failed/runs", {"message": "Fail."}, debug="true"),
        )
        assert failed[-1][0] == "error"
        seen.state("n-failed")

        # A console run with a hand-off, approved.
        console = approve(
            seen,
            "/threads/c-1/resume/unattended",
            seen.stream("/threads/c-1/runs/unattended", {"message": "Console."}, debug="true"),
        )
        assert console[-1] == ("end", {"status": "completed"})

        # A task kept pending; its progress repeats the token, then holds it again.
        pending = approve(
            seen,
            "/threads/n-pending/resume",
            seen.stream("/threads/n-pending/runs", {"message": "Report."}, debug="true"),
        )
        assert pending[-1] == ("end", {"status": "completed"})
        started = seen.state("n-pending")["agent_tasks"]
        agent.report(f"Half done. Token: {KEY}")
        clock.advance(INTERVAL)
        assert made.runtime.worker is not None
        client.portal.call(made.runtime.worker.tick)
        checked = seen.state("n-pending")["agent_tasks"]
        rows = [repr(client.portal.call(made.store.list_tasks, thread)) for thread in threads]
        agent.release()
        finished(client, agent, "task-4")
        clock.advance(INTERVAL)
        client.portal.call(made.runtime.worker.tick)
        delivered = seen.state("n-pending")

        # The list of threads and each row.
        listed = seen.call("GET", "/threads")
        assert listed.status_code == 200, listed.text
        for thread in threads:
            assert seen.call("GET", f"/threads/{thread}").status_code == 200

        # The Agents section, the one place the token's last four characters may be.
        agents = client.get("/agents").json()
        checked_agent = client.post("/agents/env.stub/check")
        rows += [repr(client.portal.call(made.store.list_tasks, t)) for t in threads]
        rows.append(repr(vars(made.store)))
        in_threads = kept(made.runtime.agent.checkpointer)
    logging.getLogger().removeHandler(written)

    # What was driven happened: the stand-in got every message with the token, and repeated
    # it where the service took it out.
    assert [m.text for m in agent.record.messages] == [
        "Greet the desk.",
        "fail: now",
        "Console greeting.",
        "hold: report",
    ]
    rpc = [ok for path, ok in agent.record.authorized if path != "/.well-known/agent-card.json"]
    assert rpc and all(rpc)
    (greeted,) = tool_results(done, "handoff_to_stub")
    assert greeted.startswith("Agent 'stub' completed task task-1") and REPEATED in greeted
    (failure,) = tool_results(failed, "handoff_to_stub")
    assert f"The stub failed this task on purpose. {REPEATED}" in failure
    assert REPEATED in tool_results(console, "handoff_to_stub")[0]
    # The progress the hand-off saw, then the one the worker learned, each without the token.
    assert started[0]["progress"]["text"] == f"Working on it. {REPEATED}"
    assert checked[0]["progress"]["text"] == f"Half done. {REPEATED}"
    (task,) = delivered["agent_tasks"]
    assert (task["status"], task["outcome_delivered"]) == ("completed", True)
    assert any(REPEATED in text for text in in_threads)
    statuses = {row["thread_id"]: row["status"] for row in listed.json()["threads"]}
    assert statuses.keys() >= set(threads)
    (entry,) = agents["agents"]
    assert (entry["token_hint"], entry["credential"]) == (HINT, "bearer")
    assert checked_agent.json()["usable"] is True
    assert captured.spans(), "telemetry recorded nothing"

    # The search: no part of the token in anything, and its last four only in the hint.
    everything = {
        "answers and streams": seen.texts,
        "the checkpointer": in_threads,
        "the agent task rows": rows,
        "telemetry": captured.texts(),
        "the log as it was written": written.lines,
        # Every record kept, formatted now. The stand-in's own server logs, under
        # ``a2a.server``, an event object it goes on changing after the record was made, which
        # a line formatted now would show as it became: those records are searched above as
        # they were written. Freyja's own A2A server (feature 009) is off here.
        "the log": logged_by_the_service(caplog),
        "the Agents section": strings(agents, but="token_hint"),
        "the check": [checked_agent.text],
    }
    for where, texts in everything.items():
        assert texts, f"nothing was searched in {where}"
        no_key(texts, KEY, MARK)
        no_hint(texts)


def test_a_token_across_the_cut_of_a_progress_text_leaves_no_part_of_itself() -> None:
    TOKENS.add([KEY], group="agents")
    start = PROGRESS_LIMIT - 10
    text = "a" * start + KEY + " and more."
    assert start < PROGRESS_LIMIT < start + len(KEY)

    found = kept_progress(text)

    # The token went first, then the text was cut: the cut falls inside the replacement.
    assert found == ("a" * start + AGENT_WITHHELD + " and more.")[:PROGRESS_LIMIT]
    assert found is not None and len(found) == PROGRESS_LIMIT
    for piece in ("sk-", "sk-re", MARK[:5], KEY[:10]):
        assert piece not in found
    # Without the token known, the cut keeps the part of it that falls before position 2,000.
    TOKENS.set((), group="agents")
    assert kept_progress(text) == text[:PROGRESS_LIMIT]


# Request 3 (T050): the lines of a refusal and of an agent that cannot be used.

REFUSING_URL = f"https://{HOST}:9444"
UNDECLARED_URL = f"https://{HOST}:9445"
VAULT_URL = f"https://{HOST}:9446"
FAR_URL = f"https://{HOST}:9447"
REFUSING_HOSTS = [f"{HOST}:{port}" for port in (9444, 9445, 9446, 9447)]


def call(tool: str, call_id: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": call_id, "name": tool, "args": args}])


def test_an_agent_s_token_is_in_no_refusal_and_no_line_about_an_agent_that_cannot_be_used(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Every agent holds ``KEY``. One accepts it, then asks for another token, so a message, a
    cancel, and a check of its task are refused; one answers 401 to a card that asks for
    nothing; one's card cannot be read without a credential; and one's host leads where
    agents may not be. Each is listed, checked, and handed work, and everything given back,
    kept, and logged is searched for the token."""
    numbers = itertools.count(1)
    refusing = make_stub("refusing", token=KEY, task_ids=lambda: f"task-{next(numbers)}")
    undeclared = make_stub("undeclared", token=NEW_KEY, declare_token=False)
    vault = make_stub("vault", token=NEW_KEY, card_token=True)
    far = make_stub("far")
    model = ScriptedChatModel(
        script=[
            call("handoff_to_refusing", "h1", message="hold: report"),
            AIMessage(content="Held."),
            call("cancel_refusing_task", "x1", task_id="task-1"),
            AIMessage(content="Not canceled."),
            call("handoff_to_refusing", "h2", message="Hello."),
            call("handoff_to_undeclared", "h3", message="Hello."),
            call("handoff_to_vault", "h4", message="Hello."),
            call("handoff_to_far", "h5", message="Hello."),
            AIMessage(content="None of them."),
        ]
    )
    urls = {
        "refusing": REFUSING_URL,
        "undeclared": UNDECLARED_URL,
        "vault": VAULT_URL,
        "far": FAR_URL,
    }
    made = make_a2a_app(
        model,
        {name: {"url": url, "token": KEY, "read_only": True} for name, url in urls.items()},
        stubs={"refusing": refusing, "undeclared": undeclared, "vault": vault, "far": far},
        a2a_agent_hosts=REFUSING_HOSTS,
        a2a_call_timeout_seconds=LIMIT,
        a2a_poll_interval_seconds=INTERVAL,
    )
    forbidden, _ = resolver(["127.0.0.1"])
    made.transports["far"] = Through(CheckedTransport(inner=Dialler(), resolve=forbidden))

    written = Written()
    logging.getLogger().addHandler(written)
    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        held = seen.stream("/threads/r-1/runs", {"message": "Hold."}, debug="true")
        assert held[-1] == ("end", {"status": "completed"})
        # The agent now asks for another token than the one Freyja holds.
        refusing.token = NEW_KEY
        assert made.runtime.worker is not None
        client.portal.call(made.runtime.worker.tick)
        canceled = seen.stream("/threads/r-1/runs", {"message": "Cancel."}, debug="true")
        handed = seen.stream("/threads/r-2/runs", {"message": "Hello."}, debug="true")
        for thread in ("r-1", "r-2"):
            seen.state(thread)
        seen.call("GET", "/tools")
        checks = [client.post(f"/agents/env.{name}/check") for name in urls]
        agents = client.get("/agents").json()
        in_threads = kept(made.runtime.agent.checkpointer)
        refusing.release()
    logging.getLogger().removeHandler(written)

    # What was driven happened: each refusal and each reason.
    assert tool_results(canceled, "cancel_refusing_task") == [
        "Agent 'refusing' refused the credential Freyja presented. The task stays pending."
    ]
    results = {
        name: tool_results(handed, f"handoff_to_{name}")
        for name in ("refusing", "undeclared", "vault", "far")
    }
    assert results["refusing"] == ["Agent 'refusing' refused the credential Freyja presented."]
    assert results["undeclared"] == [
        "Agent 'undeclared' asks for a credential its card does not declare."
    ]
    assert results["vault"] == [
        "Agent 'vault' cannot be used: The agent's card cannot be read without a credential."
    ]
    assert results["far"] == [
        "Agent 'far' cannot be used: The agent's host leads to an address agents may not be at."
    ]
    lines = [record.getMessage() for record in caplog.records]
    for start in (
        "Agent refusing refused a request (task status): ",
        "Agent refusing refused a request (cancel): ",
        "Agent refusing refused a request (message): ",
        "Agent undeclared refused a request (message): ",
        "Agent vault cannot be used: ",
        "Agent far cannot be used: ",
    ):
        assert any(line.startswith(start) for line in lines), start
    assert [m.text for m in refusing.record.messages] == ["hold: report"]
    assert undeclared.record.messages == [] and vault.record.messages == []

    everything = {
        "answers and streams": seen.texts,
        "the checkpointer": in_threads,
        "the log as it was written": written.lines,
        "the log": logged_by_the_service(caplog),
        "the Agents section": strings(agents, but="token_hint"),
        "the checks": [checked.text for checked in checks],
    }
    for where, texts in everything.items():
        assert texts, f"nothing was searched in {where}"
        no_key(texts, KEY, MARK)
        no_hint(texts)


# Request 4 (T063): a saved agent's token, entered, replaced, removed, and discarded through
# the routes, and refused for its form and for its version.

SAVED_URL = "http://127.0.0.1:9461"
MOVED_URL = "http://127.0.0.1:9462"
# The made-up tokens' last four characters.
HINTS = (KEY[-4:], NEW_KEY[-4:])


def test_a_saved_agent_s_token_is_in_nothing_its_routes_return_keep_or_log(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A saved agent is added with ``KEY``, handed work by a run whose stand-in repeats the
    token, has its token replaced by ``NEW_KEY`` and handed work again, removed, entered
    again, and discarded by a move. Requests that break the rule or name an earlier version
    are refused. Every answer, stream, thread, and line logged is searched for both tokens,
    and their last four characters stand only in ``token_hint``."""
    numbers = itertools.count(1)
    agent = make_stub(
        "helper", token=KEY, repeat_token=True, task_ids=lambda: f"task-{next(numbers)}"
    )
    model = ScriptedChatModel(
        script=[
            call("handoff_to_helper", "h1", message="With the first token."),
            AIMessage(content="Done."),
            call("handoff_to_helper", "h2", message="With the second token."),
            AIMessage(content="Done again."),
        ]
    )
    made = make_a2a_app(model, {}, secret_key=TEST_SECRET)
    made.add_stub(SAVED_URL, agent)
    made.add_stub(MOVED_URL, make_stub("helper"))
    answers: list[Any] = []

    written = Written()
    logging.getLogger().addHandler(written)
    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)

        def agents_route(method: str, path: str = "/agents", **kwargs: Any) -> Any:
            response = seen.call(method, path, **kwargs)
            if response.is_success:
                answers.append(response.json())
            return response

        # Refused before anything is saved: no token for a card that asks for one, and
        # tokens that break the rule.
        assert agents_route("POST", json={"name": "helper", "url": SAVED_URL}).status_code == 409
        for broken in (KEY[:15], KEY.replace("-", " "), (KEY * 200)[:4097]):
            body = {"name": "helper", "url": SAVED_URL, "token": broken}
            assert agents_route("POST", json=body).status_code == 422
        added = agents_route(
            "POST", json={"name": "helper", "url": SAVED_URL, "approval": "none", "token": KEY}
        )
        assert added.status_code == 201, added.text
        agent_id = added.json()["id"]
        path = f"/agents/{agent_id}"
        first = seen.stream("/threads/s-1/runs", {"message": "First."}, debug="true")
        assert first[-1] == ("end", {"status": "completed"})

        replaced = agents_route("PATCH", path, json={"version": 1, "token": NEW_KEY})
        assert replaced.status_code == 200, replaced.text
        agent.token = NEW_KEY
        second = seen.stream("/threads/s-2/runs", {"message": "Second."}, debug="true")
        assert second[-1] == ("end", {"status": "completed"})
        # An earlier version, and a token that breaks the rule, on a change.
        assert agents_route("PATCH", path, json={"version": 1, "token": KEY}).status_code == 409
        broken_change = {"version": 2, "token": KEY.replace("-", " ")}
        assert agents_route("PATCH", path, json=broken_change).status_code == 422
        steps: list[dict[str, Any]] = [
            {"version": 2, "token": None},
            {"version": 3, "token": KEY},
            {"version": 4, "url": MOVED_URL},
        ]
        for body in steps:
            assert agents_route("PATCH", path, json=body).status_code == 200
        assert agents_route("POST", f"{path}/check").status_code == 200
        agents_route("GET")
        for thread in ("s-1", "s-2"):
            seen.state(thread)
        seen.call("GET", "/tools")
        stored = repr(client.portal.call(made.saved_agents.list_agents))
        in_threads = kept(made.runtime.agent.checkpointer)
    logging.getLogger().removeHandler(written)

    # What was driven happened: both runs reached the stand-in, which repeated each token
    # where the service took it out, and each change of the token was logged.
    assert [m.text for m in agent.record.messages] == [
        "With the first token.",
        "With the second token.",
    ]
    rpc = [ok for path, ok in agent.record.authorized if path != "/.well-known/agent-card.json"]
    assert rpc and all(rpc)
    assert any(REPEATED in text for text in in_threads)
    lines = [record.getMessage() for record in caplog.records]
    assert [line for line in lines if line.startswith("Agent helper: its token was ")] == [
        "Agent helper: its token was added",
        "Agent helper: its token was replaced",
        "Agent helper: its token was removed",
        "Agent helper: its token was added",
        "Agent helper: its token was discarded by the move",
    ]
    shown = [
        agent.get("token_hint")
        for answer in answers
        for agent in [answer, answer.get("agent") or {}, *answer.get("agents", [])]
    ]
    assert set(HINTS) <= set(shown)
    # The store keeps the token encrypted, and none after the move.
    assert MARK not in stored

    everything = {
        "answers and streams": [text for text in seen.texts if "/agents" not in text],
        "the Agents answers": [
            text for answer in answers for text in strings(answer, but="token_hint")
        ],
        "the refusals": [text for text in seen.texts if "/agents" in text and " -> 2" not in text],
        "the checkpointer": in_threads,
        "the log as it was written": written.lines,
        "the log": logged_by_the_service(caplog),
    }
    for where, texts in everything.items():
        assert texts, f"nothing was searched in {where}"
        no_key(texts, KEY, NEW_KEY, MARK)
        for text in texts:
            for hint in HINTS:
                assert not holds_port(text, hint), f"{hint!r} found in {where}: {text[:300]}"
