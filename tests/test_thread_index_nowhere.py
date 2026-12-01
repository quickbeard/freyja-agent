"""Feature 007, FR-025, SC-008: the thread index returns no key and no agent's address.

The list returns text that comes from threads: how a first message begins and, for a run
that goes on without a reader, the reason it failed. A stored API key appears nowhere beyond
its last four characters (feature 004), and an agent's address nowhere outside the Agents
routes (feature 005). This file drives the routes of feature 007 with a recognizable key and
a recognizable address, through threads that finish, pause, and fail, and searches what they
returned and what the service logged.

It shares its tools with the proofs of features 004 and 005, in ``tests/nowhere.py``.
"""

import logging
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from freyja_agent.delegates.addresses import TOKENS
from tests.a2a_stub import CARD_PATH, make_stub
from tests.conftest import A2aApp, LlmApp
from tests.fakes import FailingChatModel
from tests.nowhere import (
    KEY,
    MARK,
    NEW_KEY,
    LeakyModel,
    Seen,
    found,
    holds_host,
    logged,
    no_address,
    no_host,
    no_key,
    profile,
)
from tests.unattended_helpers import Reader, idle

# A port nothing else in the suite uses, so finding it means an address got out.
PORT = 9781
URL = f"http://127.0.0.1:{PORT}"
# What a model's endpoint might answer: an error that repeats an address it was sent.
LEAKY = f"The provider could not take a request that names {URL}/ and gave up."
# The same, with the address after a line break and after letters of another script: in
# the event's JSON text these are an escape sequence written against the address.
LEAKY_ESCAPED = (
    f"The provider could not reach\nlocalhost:{PORT}/a2a, nor \u63a5\u7d9a127.0.0.1:{PORT}."
)

NOTIFY = AIMessage(
    content="",
    tool_calls=[
        {"id": "n1", "name": "send_notification", "args": {"channel": "#ops", "message": "hi"}}
    ],
)


def handoff(message: str, call_id: str, agent: str = "helper") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": f"handoff_to_{agent}", "args": {"message": message}}],
    )


def handoff_to_stub(message: str, call_id: str) -> AIMessage:
    return handoff(message, call_id, "stub")


def index_routes(seen: Seen, *threads: str) -> dict[str, str]:
    """Read the list and each thread's row; the status of each thread by its id."""
    listed = seen.call("GET", "/threads")
    assert listed.status_code == 200, listed.text
    for thread in threads:
        assert seen.call("GET", f"/threads/{thread}").status_code == 200
    return {row["thread_id"]: row["status"] for row in listed.json()["threads"]}


def test_a_key_is_in_nothing_the_thread_index_returns_or_logs(
    make_llm_app: Callable[..., LlmApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    made = make_llm_app(model="openai:env-model")
    made.models.model("saved-model").script = [NOTIFY]
    made.models.models["leaky-model"] = LeakyModel()

    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        saved = seen.call("POST", "/llm/profiles", json=profile()).json()["id"]
        assert seen.call("POST", f"/llm/profiles/{saved}/activate").status_code == 200

        # A thread that pauses, and one that finishes; the person's own text names the key's
        # mark nowhere, so what is searched for can only have come from the service.
        paused = seen.stream("/threads/k-paused/runs", {"message": "Tell #ops."})
        assert paused[-1][0] == "interrupt"
        seen.stream("/threads/k-done/runs", {"message": "Just answer."})

        # One that fails with a provider's error that repeats the key.
        leaky = seen.call(
            "POST", "/llm/profiles", json=profile(name="Leaky", model="leaky-model")
        ).json()["id"]
        assert seen.call("POST", f"/llm/profiles/{leaky}/activate").status_code == 200
        failed = seen.stream("/threads/k-failed/runs", {"message": "This one fails."})
        assert failed[-1][0] == "error"

        statuses = index_routes(seen, "k-paused", "k-done", "k-failed")
        # A row is read once more after the list settled it, and a thread nobody ran.
        index_routes(seen, "k-failed")
        assert seen.call("GET", "/threads/k-never").status_code == 404

    assert statuses == {
        "k-paused": "needs_decision",
        "k-done": "done",
        # A run started the earlier way: its error went to its own reader.
        "k-failed": "stopped",
    }
    no_key(seen.texts, MARK)
    no_key(logged(caplog), MARK)


def test_an_address_is_in_nothing_the_thread_index_returns_or_logs(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    model = FailingChatModel(
        script=[handoff("Left waiting.", "h1"), handoff("Sent once approved.", "h2")],
        final_text="Handed over.",
        # Its fourth call fails, as a provider might that repeats what it was sent.
        fail_on_call=4,
        error=LEAKY,
    )
    # A saved agent on a recognizable port; a message to it needs a person's approval.
    made = make_a2a_app(model, {}, saved={"helper": {"url": URL}})

    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        waiting = seen.stream("/threads/a-paused/runs", {"message": "Ask the helper."})
        assert waiting[-1][0] == "interrupt"

        proposed = seen.stream("/threads/a-done/runs", {"message": "Ask the helper again."})
        assert proposed[-1][0] == "interrupt"
        body = {
            "interrupt_id": proposed[-1][1]["interrupt_id"],
            "decisions": [{"type": "approve"}],
        }
        approved = seen.stream("/threads/a-done/resume", body)
        assert approved[-1] == ("end", {"status": "completed"})

        # One that fails, with an error that names the agent's address. Its stream is the
        # earlier route's own answer and is not searched here: this file is about what the
        # index returns, and the earlier route sends a model's error with the address in
        # it, which is for ``api/streaming.py`` to take out
        # (``tests/test_agents_address_nowhere.py`` has no such run yet).
        with client.stream(
            "POST", "/threads/a-failed/runs", json={"message": "This one fails."}
        ) as response:
            failed = sse_events(response.iter_lines())
        assert failed[-1][0] == "error"

        statuses = index_routes(seen, "a-paused", "a-done", "a-failed")

    # A run started the earlier way: its error went to its own reader.
    assert statuses == {"a-paused": "needs_decision", "a-done": "done", "a-failed": "stopped"}
    # The helper did receive the approved message, so the address was in use.
    assert len(made.stub_at(URL).record.messages) == 1
    no_address(seen.texts, PORT)
    no_address(logged(caplog), PORT)


# Part 2 (Phase 3): console runs, through the three routes that start, continue, and stop
# them. A failed console run is listed with its reason, the one text of a run the list holds.


def ls_call(call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": call_id, "name": "ls", "args": {"path": "/"}}])


def test_a_key_is_in_nothing_a_console_run_returns_or_logs(
    make_llm_app: Callable[..., LlmApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    made = make_llm_app(model="openai:env-model")
    saved_model = made.models.model("saved-model")
    saved_model.script = [NOTIFY, AIMessage(content="Not sent."), ls_call("l1"), ls_call("l2")]
    made.models.models["leaky-model"] = LeakyModel()

    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        saved = seen.call("POST", "/llm/profiles", json=profile()).json()["id"]
        assert seen.call("POST", f"/llm/profiles/{saved}/activate").status_code == 200

        # Each stream is watched in full, its debug events included, as the proofs of the
        # earlier routes watch theirs.
        paused = seen.stream(
            "/threads/c-paused/runs/unattended", {"message": "Tell #ops."}, debug="true"
        )
        assert paused[-1][0] == "interrupt"
        body = {"interrupt_id": paused[-1][1]["interrupt_id"], "decisions": [{"type": "reject"}]}
        decided = seen.stream("/threads/c-paused/resume/unattended", body, debug="true")
        assert decided[-1] == ("end", {"status": "completed"})

        # One that is stopped while the model works.
        saved_model.hold()
        reader = Reader(client, "/threads/c-stopped/runs/unattended", {"message": "List."})
        reader.start()
        with saved_model.held():
            assert seen.call("POST", "/threads/c-stopped/stop").status_code == 202
            seen.call("GET", "/threads/c-stopped")
        stopped = reader.finish()
        seen.texts.append(repr(stopped))
        assert stopped[-1] == ("end", {"status": "stopped"})
        idle(client, "c-stopped")
        assert seen.call("POST", "/threads/c-stopped/stop").status_code == 409

        # One that fails with a provider's error that repeats the key.
        leaky = seen.call(
            "POST", "/llm/profiles", json=profile(name="Leaky", model="leaky-model")
        ).json()["id"]
        assert seen.call("POST", f"/llm/profiles/{leaky}/activate").status_code == 200
        failed = seen.stream(
            "/threads/c-failed/runs/unattended", {"message": "This one fails."}, debug="true"
        )
        assert failed[-1][0] == "error"

        statuses = index_routes(seen, "c-paused", "c-stopped", "c-failed")
        failed_row = seen.call("GET", "/threads/c-failed").json()

    assert statuses == {"c-paused": "done", "c-stopped": "stopped", "c-failed": "failed"}
    # The reason is there, with the key taken out of it.
    assert "Incorrect API key provided" in failed_row["error"]["message"]
    no_key(seen.texts, MARK)
    no_key(logged(caplog), MARK)


def test_an_address_is_in_nothing_a_console_run_returns_or_logs(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    model = FailingChatModel(
        script=[
            handoff("Sent once approved.", "h1"),
            AIMessage(content="Handed over."),
            handoff("Left waiting.", "h2"),
        ],
        final_text="Handed over.",
        fail_on_call=4,
        error=LEAKY,
    )
    made = make_a2a_app(model, {}, saved={"helper": {"url": URL}})

    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        # Each stream is watched in full, its debug events included, as the proofs of the
        # earlier routes watch theirs.
        proposed = seen.stream(
            "/threads/c-done/runs/unattended", {"message": "Ask the helper."}, debug="true"
        )
        assert proposed[-1][0] == "interrupt"
        body = {
            "interrupt_id": proposed[-1][1]["interrupt_id"],
            "decisions": [{"type": "approve"}],
        }
        approved = seen.stream("/threads/c-done/resume/unattended", body, debug="true")
        assert approved[-1] == ("end", {"status": "completed"})
        waiting = seen.stream(
            "/threads/c-paused/runs/unattended", {"message": "Again."}, debug="true"
        )
        assert waiting[-1][0] == "interrupt"
        assert seen.call("POST", "/threads/c-paused/stop").status_code == 409

        # One that fails, with an error that names the agent's address: the list gives a
        # failed console run's reason, the one text of a run it holds.
        failed = seen.stream(
            "/threads/c-failed/runs/unattended", {"message": "This one fails."}, debug="true"
        )
        assert failed[-1][0] == "error"
        # The debug stream carried the failed step, whose error named the address.
        assert any(kind == "debug" for kind, _ in failed)

        # One whose error writes the address after a line break and after other letters.
        model.error = LEAKY_ESCAPED
        model.fail_on_call = model.calls + 1
        escaped = seen.stream(
            "/threads/c-escaped/runs/unattended", {"message": "This one fails too."}, debug="true"
        )
        assert escaped[-1][0] == "error"
        escaped_row = seen.call("GET", "/threads/c-escaped").json()

        statuses = index_routes(seen, "c-done", "c-paused", "c-failed")
        failed_row = seen.call("GET", "/threads/c-failed").json()

    assert statuses == {
        "c-done": "done",
        "c-paused": "needs_decision",
        "c-failed": "failed",
        "c-escaped": "failed",
    }
    # The reason is given, to the run's reader and in the list, and it is the one that named
    # the address, without the address: a console run's error is cleaned where it passes.
    assert failed[-1][1]["code"] == "model_error"
    assert "could not take a request that names" in failed[-1][1]["message"]
    assert failed_row["error"]["message"] == failed[-1][1]["message"]
    # The rest of such a reason is kept as it was: only the address is taken out.
    assert escaped[-1][1]["message"].startswith("The model request failed: The provider could")
    assert "\n" in escaped[-1][1]["message"]
    assert "\u63a5\u7d9a" in escaped_row["error"]["message"]
    assert len(made.stub_at(URL).record.messages) == 1
    no_address(seen.texts, PORT)
    no_address(logged(caplog), PORT)


# Phase 14, T125: an address that became an agent's after a run failed. The reason was kept
# when the address was no agent's, so nothing took it out then; it is cleaned again where a
# row is answered, as a card's details are cleaned again where they are used.
LATER_PORT = 9783
LATER_URL = f"http://127.0.0.1:{LATER_PORT}"


def test_an_address_saved_as_an_agent_after_a_run_failed_is_not_in_its_row(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    model = FailingChatModel(
        script=[],
        fail_on_call=1,
        error=f"The provider could not take a request that names {LATER_URL}/ and gave up.",
    )
    made = make_a2a_app(model, {})
    made.add_stub(LATER_URL, make_stub("later"))

    with TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        failed = seen.stream("/threads/l-failed/runs/unattended", {"message": "This one fails."})
        assert failed[-1][0] == "error"
        # No agent has the address yet: the reason is kept and given as it was.
        before = seen.call("GET", "/threads/l-failed").json()
        assert found(before["error"]["message"], LATER_PORT)

        added = client.post("/agents", json={"name": "later", "url": LATER_URL})
        assert added.status_code == 201, added.text

        after = Seen(client, sse_events)
        statuses = index_routes(after, "l-failed")
        row = after.call("GET", "/threads/l-failed").json()

    assert statuses == {"l-failed": "failed"}
    assert row["error"]["code"] == "model_error"
    assert "could not take a request that names" in row["error"]["message"]
    no_address(after.texts, LATER_PORT)


# Feature 006, T009: a remote agent's host. A console run's events keep a host by itself, by
# the owner's answer of 2026-11-30 (FR-023), and lose the whole address; the reason the list
# keeps and gives loses the host by itself as well, and so does every line logged.
REMOTE_HOST = "remote-agents.example"
REMOTE_URL = f"https://{REMOTE_HOST}:9784"


def test_a_remote_host_is_in_no_row_of_the_list_and_in_no_line_logged(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, caplog: pytest.LogCaptureFixture
) -> None:
    model = FailingChatModel(
        script=[],
        fail_on_call=1,
        error=(
            f"The provider could not take a request that names {REMOTE_HOST} and "
            f"{REMOTE_URL}/a2a, and gave up."
        ),
    )
    made = make_a2a_app(
        model,
        {},
        saved={"helper": {"url": REMOTE_URL}},
        a2a_agent_hosts=[f"{REMOTE_HOST}:9784"],
    )

    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        seen = Seen(client, sse_events)
        failed = seen.stream("/threads/x-failed/runs/unattended", {"message": "This one fails."})
        assert failed[-1][0] == "error"
        rows = Seen(client, sse_events)
        statuses = index_routes(rows, "x-failed")
        row = rows.call("GET", "/threads/x-failed").json()

    assert statuses == {"x-failed": "failed"}
    assert "could not take a request that names" in row["error"]["message"]
    # The run's reader was given the host by itself, as a console run gives every text, and
    # not the whole address.
    assert holds_host(failed[-1][1]["message"], REMOTE_HOST)
    no_address(seen.texts, 9784)
    # The list's rows hold neither.
    no_host(rows.texts, REMOTE_HOST)
    no_address(rows.texts, 9784)
    no_host(logged(caplog), REMOTE_HOST)
    no_address(logged(caplog), 9784)


# Feature 006, T082: a failed run whose error came from a refused token. The agent is on a
# remote host the deployment lists; its stand-in asks for ``KEY`` while Freyja presents
# ``NEW_KEY``, so the hand-off is refused, and the model then fails with an error that repeats
# the token Freyja presented, the agent's address, and its host. The index's answers and every
# line logged hold neither token, not even a hint of one, nor the address nor the host.
REFUSING_HOST = "remote-agents.example"
REFUSING_PORT = 9785
REFUSING_URL = f"https://{REFUSING_HOST}:{REFUSING_PORT}"
REFUSED_RESULT = "Agent 'stub' refused the credential Freyja presented."
# The logger of the A2A SDK's server, which here is the stand-in's alone: it is the agent's
# own log, not the service's.
STAND_IN_SERVER = "a2a.server"


@pytest.fixture
def no_agent_tokens() -> Iterator[None]:
    """The registry adds an environment agent's token to the process's scrubber for good;
    the test starts and ends without one."""
    TOKENS.set((), group="agents")
    yield
    TOKENS.set((), group="agents")


@pytest.mark.parametrize("level", [logging.DEBUG, logging.INFO], ids=["DEBUG", "INFO"])
@pytest.mark.usefixtures("no_agent_tokens")
def test_a_run_failed_after_a_refused_token_leaves_no_token_or_host_in_the_index_or_log(
    make_a2a_app: Callable[..., A2aApp],
    sse_events: Any,
    caplog: pytest.LogCaptureFixture,
    level: int,
) -> None:
    stub = make_stub("stub", token=KEY)
    model = FailingChatModel(
        script=[handoff_to_stub("Hello.", "h1"), handoff_to_stub("Hello again.", "h2")],
        fail_on_call=2,
        error=(
            f"401 from {REFUSING_URL}/a2a: Bearer {NEW_KEY} was refused by {REFUSING_HOST}, "
            "and the provider gave up."
        ),
    )
    made = make_a2a_app(
        model,
        {"stub": {"url": REFUSING_URL, "read_only": True, "token": NEW_KEY}},
        stubs={"stub": stub},
        a2a_agent_hosts=[f"{REFUSING_HOST}:{REFUSING_PORT}"],
    )

    with caplog.at_level(level), TestClient(made.app) as client:
        # A console run, which the list keeps the reason of, and one started the earlier way.
        runs = Seen(client, sse_events)
        failed = runs.stream(
            "/threads/r-failed/runs/unattended", {"message": "Ask the helper."}, debug="true"
        )
        assert failed[-1][0] == "error"
        refused = [
            message["content"]
            for message in runs.state("r-failed")["messages"]
            if message["type"] == "tool"
        ]
        model.fail_on_call = model.calls + 2
        with client.stream(
            "POST", "/threads/r-stopped/runs", json={"message": "Ask it again."}
        ) as response:
            stopped = sse_events(response.iter_lines())
        assert stopped[-1][0] == "error"

        rows = Seen(client, sse_events)
        statuses = index_routes(rows, "r-failed", "r-stopped")
        row = rows.call("GET", "/threads/r-failed").json()
        # Read again after the list settled both rows.
        index_routes(rows, "r-failed", "r-stopped")

    # The hand-offs were refused: each carried Freyja's token, which the agent did not take,
    # and nothing reached it.
    assert refused == [REFUSED_RESULT]
    assert stub.record.messages == []
    carried = [ok for path, ok in stub.record.authorized if path != CARD_PATH]
    assert carried == [False, False]
    assert statuses == {"r-failed": "failed", "r-stopped": "stopped"}
    # The reason is kept and given, without the token, the address, or the host.
    assert row["error"]["code"] == "model_error"
    assert "was refused by" in row["error"]["message"]
    # The index: neither token, nor a hint of either, nor the agent's address or host.
    no_key(rows.texts, MARK, NEW_KEY[-4:], KEY[-4:])
    no_address(rows.texts, REFUSING_PORT)
    no_host(rows.texts, REFUSING_HOST)
    # The console run's own stream may keep a host by itself (FR-023), and nothing else.
    no_key(runs.texts, MARK)
    no_address(runs.texts, REFUSING_PORT)
    # Every line the service logged, at either level.
    lines = [
        caplog.handler.format(record)
        for record in caplog.records
        if not record.name.startswith(STAND_IN_SERVER)
    ]
    assert lines
    no_key(lines, MARK)
    no_address(lines, REFUSING_PORT)
    no_host(lines, REFUSING_HOST)
