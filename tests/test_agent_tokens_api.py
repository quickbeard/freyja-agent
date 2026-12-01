"""Feature 006, request 4: a saved agent's token, entered, replaced, and removed through the
Agents routes (FR-006, FR-008 to FR-011, FR-019, FR-020, FR-022, FR-027; tasks T063).

A token is given with an add (``POST /agents``) and with a change (``PATCH
/agents/{id}``), where leaving it out keeps it, a string replaces it, and null removes it. It
is stored encrypted under ``FREYJA_SECRET_KEY`` and belongs to the scheme, host, and port it
was entered for: a move elsewhere without a token discards it. A change of the token reaches
the runs that start after it, and a run resumed after it, and not a run in progress.

Every agent is the stand-in, inside the test process, which records each request's path and
whether it carried ``Bearer <token>`` with the token it expects at that moment. A test changes
the token a stand-in expects between two runs, so a request it accepted shows which token was
sent. Saved agents are put in the store before the app starts with ``seed``, encrypted as the
route encrypts them, or added through the route.

What is driven: an add with a token, locally and at a remote agent host, and one without a
token for a card that asks for one; a change that keeps, replaces, and removes the token, and
one at a version that is no longer current; each refusal (no secret, a caller's token, a
token that breaks the rule); the three kinds of move; a run in progress, the next run, and a
paused hand-off approved after a replacement and after a removal; a secret that changed and a
caller named later; the warning of FR-019 and the lines of FR-027; and requests from a page of
another origin. No answer holds the token, and only ``token_hint`` holds its last four.
"""

import asyncio
import json
import logging
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from freyja_agent.delegates.addresses import TOKENS
from freyja_agent.delegates.agent_tokens import decrypt_token, encrypt_token
from freyja_agent.runtime.saved_agents import SavedAgentRecord, StoredToken
from tests.a2a_stub import CARD_PATH, StubAgent, make_stub, stub_card
from tests.conftest import TEST_SECRET, A2aApp, ServerApp, holds_port, saved_card
from tests.fakes import LabelledChatModel, ScriptedChatModel
from tests.nowhere import KEY, MARK, NEW_KEY, holds_host
from tests.test_a2a_gate import resume
from tests.test_a2a_handoff import DONE, handoff, run, tool_results
from tests.test_agents_address_nowhere import under
from tests.test_agents_api import FROM_ANOTHER_ORIGIN

Events = list[tuple[str, Any]]

ROUTES = "freyja_agent.api.agents"
REGISTRY = "freyja_agent.delegates.agent_registry"
# Ports nothing else in the suite uses.
HELPER_PORT = 9451
HELPER_URL = f"http://127.0.0.1:{HELPER_PORT}"
# Another port, whose card asks for no credential, and another, whose card asks for a token.
OPEN_URL = "http://127.0.0.1:9452"
GUARDED_URL = "http://127.0.0.1:9453"
# The same scheme, host, and port as the helper's, with a path.
PATH = "/agents/other"
PATH_URL = f"{HELPER_URL}{PATH}"
DESK_URL = "http://127.0.0.1:9454"
PLAIN_URL = "http://127.0.0.1:9455"
PORTS = (str(HELPER_PORT), "9452", "9453", "9454", "9455", "9456", "9457")
REMOTE_HOST = "remote-agents.example"
REMOTE_HTTP = f"http://{REMOTE_HOST}:9456"
REMOTE_HTTPS = f"https://{REMOTE_HOST}:9457"
AGENT_HOSTS = [f"{REMOTE_HOST}:9456", f"{REMOTE_HOST}:9457"]

# The sentences of contracts/agents-api.md, written out so that a change of either side shows.
MISSING = "The agent asks for a bearer token, and none is configured for it."
UNREADABLE = (
    "The agent's stored token cannot be read with the current FREYJA_SECRET_KEY; enter it "
    "again or remove the agent."
)
IS_CALLERS = "The agent's stored token is one this deployment accepts from a caller; enter another."
WARNING = (
    "its token is sent to an address on another machine without encryption, where others on "
    "the network path can read it"
)


@pytest.fixture(autouse=True)
def forget_agent_tokens() -> Iterator[None]:
    """The registry and the routes add a token to the process's scrubber for good; each test
    here starts and ends without one."""
    TOKENS.set((), group="agents")
    yield
    TOKENS.set((), group="agents")


def seed(
    made: A2aApp,
    stub: StubAgent,
    *,
    name: str = "helper",
    url: str = HELPER_URL,
    token: str | None = KEY,
    read_only: bool = False,
    secret: str = TEST_SECRET,
) -> SavedAgentRecord:
    """Save ``name`` at ``url`` before the app starts, with ``token`` encrypted under
    ``secret``, as the route stores it."""
    made.add_stub(url, stub)
    stored = None
    if token is not None:
        stored = StoredToken(encrypt_token(SecretStr(token), SecretStr(secret)), token[-4:])
    record = asyncio.run(
        made.saved_agents.add(
            name=name, url=url, card=saved_card(stub), read_only=read_only, token=stored
        )
    )
    made.saved[name] = record
    return record


def add(client: TestClient, name: str = "helper", url: str = HELPER_URL, **more: Any) -> Any:
    return client.post("/agents", json={"name": name, "url": url, **more})


def change(client: TestClient, agent_id: str, **body: Any) -> Any:
    return client.patch(f"/agents/{agent_id}", json=body)


def refusal(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    detail = response.json()["detail"]
    assert detail["code"] == code, detail
    return detail


def entry(client: TestClient, name: str = "helper") -> dict[str, Any]:
    response = client.get("/agents")
    assert response.status_code == 200, response.text
    (found,) = [agent for agent in response.json()["agents"] if agent["name"] == name]
    return found


def stored(client: TestClient, made: A2aApp, agent_id: str) -> SavedAgentRecord:
    record = client.portal.call(made.saved_agents.get_agent, agent_id)
    assert record is not None
    return record


def plain_token(record: SavedAgentRecord, secret: str = TEST_SECRET) -> str:
    """The token the store holds for ``record``, decrypted: what a link would present."""
    assert record.token_encrypted is not None
    assert MARK not in record.token_encrypted
    return decrypt_token(record.token_encrypted, SecretStr(secret)).get_secret_value()


def calls(stub: StubAgent, since: int = 0, until: int | None = None) -> list[bool]:
    """Whether each request after the card's, from the ``since``-th request to the
    ``until``-th, carried the token the stand-in expected at that moment."""
    return [ok for path, ok in stub.record.authorized[since:until] if path != CARD_PATH]


def only_cards(stub: StubAgent, since: int = 0) -> None:
    """Every request from the ``since``-th on asked for the card, and none carried a
    header."""
    assert stub.record.headers[since:] == [(CARD_PATH, False)] * len(stub.record.headers[since:])


def content(events: Events, agent: str = "helper") -> str:
    (result,) = tool_results(events, f"handoff_to_{agent}")
    return result["content"]


def checked(client: TestClient, agent_id: str) -> dict[str, Any]:
    response = client.post(f"/agents/{agent_id}/check")
    assert response.status_code == 200, response.text
    return response.json()


def no_token(*texts: str) -> None:
    for text in texts:
        assert MARK not in text, text[:400]


def token_lines(caplog: pytest.LogCaptureFixture, name: str = "helper") -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith(f"Agent {name}: its token was ")
    ]


# 1. An add with a token, and one without a token for a card that asks for one.


@pytest.mark.parametrize("url", [HELPER_URL, REMOTE_HTTPS], ids=["local", "remote"])
def test_an_agent_added_with_a_token_keeps_it_encrypted_and_the_next_hand_off_carries_it(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, url: str
) -> None:
    stub = make_stub("helper", token=KEY)
    model = ScriptedChatModel(script=[handoff("Hello.", agent="helper"), DONE])
    made = make_a2a_app(model, {}, secret_key=TEST_SECRET, a2a_agent_hosts=AGENT_HOSTS)
    made.add_stub(url, stub)
    with TestClient(made.app) as client:
        response = add(client, url=url, approval="none", token=KEY)
        assert response.status_code == 201, response.text
        agent = response.json()
        listed = entry(client)
        record = stored(client, made, agent["id"])
        before_the_run = len(stub.record.headers)
        events = run(client, "a-1", sse_events)

    assert (agent["token_hint"], agent["credential"], agent["state"]) == (
        "0001",
        "bearer",
        "reachable",
    )
    assert (listed["token_hint"], listed["credential"]) == ("0001", "bearer")
    # Kept encrypted under the secret, with its last four in clear.
    assert (record.token_hint, record.token_version) == ("0001", 0)
    assert plain_token(record) == KEY
    no_token(response.text, repr(record))
    # The add read the card, without the token.
    assert before_the_run >= 1
    assert stub.record.headers[:before_the_run] == [(CARD_PATH, False)] * before_the_run
    # The next run's hand-off carried it on every call.
    assert content(events).startswith("Agent 'helper' completed task ")
    assert [message.text for message in stub.record.messages] == ["Hello."]
    sent = calls(stub, before_the_run)
    assert sent and all(sent)


def test_an_add_without_a_token_for_an_agent_that_asks_for_one_is_refused_and_saves_nothing(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    stub = make_stub("helper", token=KEY)
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    made.add_stub(HELPER_URL, stub)
    with TestClient(made.app) as client:
        response = add(client)
        saved = client.portal.call(made.saved_agents.list_agents)
        revision = client.portal.call(made.saved_agents.revision)

    assert response.status_code == 409, response.text
    assert response.json() == {
        "detail": {"code": "agent_unusable", "reason": "credential_missing", "message": MISSING}
    }
    assert (saved, revision) == ([], 0)
    assert stub.record.messages == []
    only_cards(stub)


# 2. A change keeps, replaces, and removes the token.


def test_a_change_without_a_token_keeps_it_with_one_replaces_it_and_with_null_removes_it(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    stub = make_stub("helper", token=KEY)
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, stub)
    with TestClient(made.app) as client:
        before = len(stub.record.headers)
        kept = change(client, record.id, version=1, approval="none")
        kept_record = stored(client, made, record.id)
        replaced = change(client, record.id, version=2, token=NEW_KEY)
        replaced_record = stored(client, made, record.id)
        removed = change(client, record.id, version=3, token=None)
        removed_record = stored(client, made, record.id)
        after = len(stub.record.headers)
        listed = entry(client)
        unusable = client.get("/agents").json()["unusable"]

    for response in (kept, replaced, removed):
        assert response.status_code == 200, response.text
        assert response.json()["given_up"] == 0
        # What the card asked for at the last read: a token change reads no card, and the
        # new link keeps what the link it replaces read (review of request 4, finding 2).
        assert response.json()["agent"]["credential"] == "bearer"
        no_token(response.text)
    assert kept.json()["agent"]["credential"] == "bearer"
    # Left out: kept.
    assert (kept.json()["agent"]["token_hint"], kept.json()["agent"]["version"]) == ("0001", 2)
    assert plain_token(kept_record) == KEY and kept_record.token_version == 0
    # A string: replaced, which is a change of its own.
    assert (replaced.json()["agent"]["token_hint"], replaced.json()["agent"]["version"]) == (
        "0002",
        3,
    )
    assert plain_token(replaced_record) == NEW_KEY and replaced_record.token_version == 1
    # Null: removed.
    assert (removed.json()["agent"]["token_hint"], removed.json()["agent"]["version"]) == (
        None,
        4,
    )
    assert (removed_record.token_encrypted, removed_record.token_hint) == (None, None)
    assert removed_record.token_version == 2
    assert listed["token_hint"] is None
    # Its card asked for a bearer token: it is listed as unreachable with that reason at once,
    # until a token is entered, though nothing was read (US3-AC7; convergence, T093).
    assert (listed["state"], listed["reason"]) == ("unreachable", MISSING)
    assert removed.json()["agent"]["state"] == "unreachable"
    assert unusable == 1
    # And warned about once it is found, naming the agent alone (FR-027; convergence, T103).
    warned = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and "cannot be used" in record.getMessage()
    ]
    assert warned == [f"Agent helper cannot be used: {MISSING}"]
    # A change of the token reads no card and contacts no agent.
    assert after == before


def test_a_change_of_the_token_at_a_version_that_is_not_current_is_refused(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    with TestClient(made.app) as client:
        assert change(client, record.id, version=1, approval="none").status_code == 200
        current = stored(client, made, record.id)
        revision = client.portal.call(made.saved_agents.revision)
        responses = [
            change(client, record.id, version=1, token=NEW_KEY),
            change(client, record.id, version=1, token=None),
            change(client, record.id, version=3, token=NEW_KEY),
        ]
        after = stored(client, made, record.id)
        revision_after = client.portal.call(made.saved_agents.revision)

    for response in responses:
        refusal(response, 409, "agent_changed")
        no_token(response.text)
    assert after == current and plain_token(after) == KEY
    assert revision_after == revision


# 3. The refusals: no secret, a caller's token, a token that breaks the rule.


def test_with_no_secret_a_token_is_refused_while_agents_without_one_still_work(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    desk = make_stub("desk", token=KEY)
    helper = make_stub("helper", token=KEY)
    plain = make_stub("plain")
    model = ScriptedChatModel(
        script=[
            handoff("To the desk.", agent="desk"),
            DONE,
            handoff("To the plain one.", agent="plain", call_id="h2"),
            DONE,
        ]
    )
    made = make_a2a_app(
        model,
        {"desk": {"url": DESK_URL, "token": KEY, "read_only": True}},
        stubs={"desk": desk},
        secret_key=None,
    )
    made.add_stub(HELPER_URL, helper)
    made.add_stub(PLAIN_URL, plain)
    with TestClient(made.app) as client:
        with_token = add(client, token=KEY)
        nothing_saved = client.portal.call(made.saved_agents.list_agents)
        without = add(client, "plain", PLAIN_URL, approval="none")
        assert without.status_code == 201, without.text
        plain_id = without.json()["id"]
        plain_record = stored(client, made, plain_id)
        changed = change(client, plain_id, version=1, token=KEY)
        after = stored(client, made, plain_id)
        to_desk = run(client, "s-1", sse_events)
        to_plain = run(client, "s-2", sse_events)
        desk_entry = entry(client, "desk")

    for response in (with_token, changed):
        detail = refusal(response, 409, "secret_not_configured")
        assert "FREYJA_SECRET_KEY" in detail["message"]
        no_token(response.text)
    assert nothing_saved == []
    assert after == plain_record
    assert (without.json()["token_hint"], without.json()["credential"]) == (None, "none")
    # The environment's agent keeps its token, which is not stored, and is sent it.
    assert (desk_entry["token_hint"], desk_entry["state"]) == ("0001", "reachable")
    assert content(to_desk, "desk").startswith("Agent 'desk' completed task ")
    sent = calls(desk)
    assert sent and all(sent)
    assert content(to_plain, "plain").startswith("Agent 'plain' completed task ")
    assert helper.record.messages == []


def test_a_token_equal_to_a_caller_s_is_refused_on_an_add_and_a_change(
    make_a2a_server_app: Callable[..., ServerApp],
) -> None:
    server = make_a2a_server_app(
        ScriptedChatModel(),
        agents={},
        a2a_server_callers={"alpha": {"token": NEW_KEY}},
        secret_key=TEST_SECRET,
    )
    made = server.a2a
    made.add_stub(HELPER_URL, make_stub("helper", token=KEY))
    with TestClient(made.app) as client:
        refused_add = add(client, token=NEW_KEY)
        nothing_saved = client.portal.call(made.saved_agents.list_agents)
        added = add(client, token=KEY)
        assert added.status_code == 201, added.text
        agent_id = added.json()["id"]
        before = stored(client, made, agent_id)
        refused_change = change(client, agent_id, version=1, token=NEW_KEY)
        after = stored(client, made, agent_id)

    for response in (refused_add, refused_change):
        refusal(response, 409, "token_not_allowed")
        no_token(response.text)
        # Named by its rule: not the caller.
        assert "alpha" not in response.text
    assert nothing_saved == []
    assert after == before and plain_token(after) == KEY


def malformed() -> list[Any]:
    """Tokens that break the rule, made here so that none is written out in the source."""
    return [
        KEY[:15],
        KEY.replace("-", " "),
        KEY + "é",
        KEY + "\n",
        (KEY * 200)[:4097],
        "",
    ]


@pytest.mark.parametrize("number", range(len(malformed())))
def test_a_token_that_breaks_the_rule_is_refused_without_being_repeated(
    make_a2a_app: Callable[..., A2aApp], number: int
) -> None:
    token = malformed()[number]
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    made.add_stub(OPEN_URL, make_stub("other", token=KEY))
    with TestClient(made.app) as client:
        added = add(client, "other", OPEN_URL, token=token)
        changed = change(client, record.id, version=1, token=token)
        saved = client.portal.call(made.saved_agents.list_agents)

    for response in (added, changed):
        assert response.status_code == 422, response.text
        (error,) = response.json()["detail"]
        assert set(error) == {"type", "loc", "msg"}
        assert error["loc"] == ["body", "token"]
        no_token(response.text)
    assert saved == [record]


# 4. Moves.


def test_a_move_to_another_port_whose_card_asks_for_nothing_discards_the_token(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    made.add_stub(OPEN_URL, make_stub("helper"))
    with caplog.at_level(logging.INFO), TestClient(made.app) as client:
        response = change(client, record.id, version=1, url=OPEN_URL)
        moved = stored(client, made, record.id)
        listed = entry(client)

    assert response.status_code == 200, response.text
    agent = response.json()["agent"]
    assert (agent["url"], agent["token_hint"], agent["credential"]) == (OPEN_URL, None, "none")
    assert listed["token_hint"] is None
    assert (moved.token_encrypted, moved.token_hint, moved.token_version) == (None, None, 1)
    assert token_lines(caplog) == ["Agent helper: its token was discarded by the move"]


def test_a_move_to_another_port_whose_card_asks_for_a_token_needs_one(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    guarded = make_stub("helper", token=NEW_KEY)
    made.add_stub(GUARDED_URL, guarded)
    with TestClient(made.app) as client:
        revision = client.portal.call(made.saved_agents.revision)
        refused = change(client, record.id, version=1, url=GUARDED_URL)
        unchanged = stored(client, made, record.id)
        revision_after = client.portal.call(made.saved_agents.revision)
        moved = change(client, record.id, version=1, url=GUARDED_URL, token=NEW_KEY)
        kept = stored(client, made, record.id)

    assert refused.json() == {
        "detail": {"code": "agent_unusable", "reason": "credential_missing", "message": MISSING}
    }
    assert unchanged == record and revision_after == revision
    assert moved.status_code == 200, moved.text
    agent = moved.json()["agent"]
    assert (agent["url"], agent["token_hint"], agent["credential"]) == (
        GUARDED_URL,
        "0002",
        "bearer",
    )
    assert plain_token(kept) == NEW_KEY
    assert (kept.address_version, kept.token_version) == (2, 1)
    # Only cards were read there, without a header.
    only_cards(guarded)
    no_token(refused.text, moved.text)


def test_a_move_of_the_path_alone_keeps_the_token(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    there = make_stub("helper", token=KEY)
    # Served under the path, as behind a gateway: its card is read there.
    there.app = under(there.app, PATH)
    made.add_stub(PATH_URL, there)
    with caplog.at_level(logging.INFO), TestClient(made.app) as client:
        response = change(client, record.id, version=1, url=PATH_URL)
        kept = stored(client, made, record.id)

    assert response.status_code == 200, response.text
    agent = response.json()["agent"]
    assert (agent["url"], agent["token_hint"], agent["credential"]) == (PATH_URL, "0001", "bearer")
    assert plain_token(kept) == KEY
    assert (kept.address_version, kept.token_version) == (2, 0)
    assert token_lines(caplog) == []


# 5. Runs: in progress, next, and resumed.


def test_a_run_in_progress_keeps_its_token_and_the_next_run_uses_the_new_one(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    stub = make_stub("helper", token=KEY)
    model = LabelledChatModel(
        script=[
            handoff("During.", agent="helper"),
            DONE,
            handoff("After.", agent="helper", call_id="h2"),
            DONE,
        ]
    )
    made = make_a2a_app(model, {}, secret_key=TEST_SECRET)
    record = seed(made, stub, read_only=True)
    streamed: dict[str, Events] = {}
    with TestClient(made.app) as client:
        model.hold()
        running = threading.Thread(
            target=lambda: streamed.update(events=run(client, "r-1", sse_events))
        )
        running.start()
        with model.held():
            # The run has reached its model, with its set of agents, when the token changes.
            replaced = change(client, record.id, version=1, token=NEW_KEY)
        running.join(10)
        assert not running.is_alive()
        during = len(stub.record.authorized)
        # From here on the stand-in expects the new token.
        stub.token = NEW_KEY
        following = run(client, "r-2", sse_events)

    assert replaced.status_code == 200, replaced.text
    assert content(streamed["events"]).startswith("Agent 'helper' completed task ")
    assert content(following).startswith("Agent 'helper' completed task ")
    assert [message.text for message in stub.record.messages] == ["During.", "After."]
    # The run in progress sent the token it started with; the next run the new one.
    first = calls(stub, until=during)
    assert first and all(first)
    second = calls(stub, during)
    assert second and all(second)


def test_a_paused_hand_off_approved_after_a_replacement_sends_the_new_token(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    stub = make_stub("helper", token=KEY)
    model = ScriptedChatModel(script=[handoff("Paused.", agent="helper"), DONE])
    made = make_a2a_app(model, {}, secret_key=TEST_SECRET)
    record = seed(made, stub)
    with TestClient(made.app) as client:
        paused = run(client, "p-1", sse_events)
        assert paused[-1][0] == "interrupt", paused[-1]
        assert change(client, record.id, version=1, token=NEW_KEY).status_code == 200
        stub.token = NEW_KEY
        since = len(stub.record.authorized)
        resumed = resume(client, "p-1", [{"type": "approve"}], sse_events)

    assert resumed[-1] == ("end", {"status": "completed"})
    assert content(resumed).startswith("Agent 'helper' completed task ")
    assert [message.text for message in stub.record.messages] == ["Paused."]
    sent = calls(stub, since)
    assert sent and all(sent)


def test_after_a_removal_a_paused_hand_off_to_an_agent_that_asks_for_a_token_is_an_error(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    stub = make_stub("helper", token=KEY)
    model = ScriptedChatModel(script=[handoff("Paused.", agent="helper"), DONE])
    made = make_a2a_app(model, {}, secret_key=TEST_SECRET)
    record = seed(made, stub)
    with TestClient(made.app) as client:
        paused = run(client, "p-2", sse_events)
        assert paused[-1][0] == "interrupt", paused[-1]
        since = len(stub.record.headers)
        assert change(client, record.id, version=1, token=None).status_code == 200
        resumed = resume(client, "p-2", [{"type": "approve"}], sse_events)

    assert resumed[-1] == ("end", {"status": "completed"})
    result = content(resumed)
    assert MISSING in result and result.startswith("Agent 'helper' ")
    assert stub.record.messages == []
    only_cards(stub, since)


# 6. The secret and the callers.


def test_after_the_secret_changes_the_agent_is_unreachable_until_its_token_is_entered_again(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any
) -> None:
    stub = make_stub("helper", token=KEY)
    model = ScriptedChatModel(
        script=[
            handoff("Before.", agent="helper"),
            DONE,
            handoff("After.", agent="helper", call_id="h2"),
            DONE,
        ]
    )
    # The token was stored under the secret the suite uses, and the service now has another.
    made = make_a2a_app(model, {}, secret_key=Fernet.generate_key().decode())
    record = seed(made, stub, read_only=True, secret=TEST_SECRET)
    with TestClient(made.app) as client:
        listed = entry(client)
        found = checked(client, record.id)
        before = run(client, "k-1", sse_events)
        unread = len(stub.record.headers)
        entered = change(client, record.id, version=1, token=KEY)
        usable = checked(client, record.id)
        since = len(stub.record.authorized)
        after = run(client, "k-2", sse_events)

    # The service started, and the agent cannot be used, in the service's words.
    assert (listed["state"], listed["reason"]) == ("unreachable", UNREADABLE)
    assert (found["usable"], found["reason"], found["message"]) == (
        False,
        "credential_unreadable",
        UNREADABLE,
    )
    assert UNREADABLE in content(before)
    # Until the token was entered again, only the card was asked for, without a header.
    assert unread >= 1
    assert stub.record.headers[:unread] == [(CARD_PATH, False)] * unread
    # Entered again, under the current secret, it is usable.
    assert entered.status_code == 200, entered.text
    assert entered.json()["agent"]["token_hint"] == KEY[-4:]
    assert usable["usable"] is True
    assert content(after).startswith("Agent 'helper' completed task ")
    assert [message.text for message in stub.record.messages] == ["After."]
    sent = calls(stub, since)
    assert sent and all(sent)
    no_token(str(listed), str(found), entered.text)


def test_a_caller_named_later_whose_token_is_the_stored_one_makes_the_agent_unusable(
    make_a2a_server_app: Callable[..., ServerApp], sse_events: Any
) -> None:
    stub = make_stub("helper", token=KEY)
    model = ScriptedChatModel(
        script=[
            handoff("Before.", agent="helper"),
            DONE,
            handoff("After.", agent="helper", call_id="h2"),
            DONE,
        ]
    )
    # The agent was saved with its token before a caller was named with the same one.
    server = make_a2a_server_app(
        model, agents={}, a2a_server_callers={"alpha": {"token": KEY}}, secret_key=TEST_SECRET
    )
    made = server.a2a
    record = seed(made, stub, read_only=True)
    with TestClient(made.app) as client:
        listed = entry(client)
        found = checked(client, record.id)
        before = run(client, "c-1", sse_events)
        refused_cards = len(stub.record.headers)
        entered = change(client, record.id, version=1, token=NEW_KEY)
        stub.token = NEW_KEY
        usable = checked(client, record.id)
        since = len(stub.record.authorized)
        after = run(client, "c-2", sse_events)

    assert (listed["state"], listed["reason"]) == ("unreachable", IS_CALLERS)
    assert (found["usable"], found["reason"], found["message"]) == (
        False,
        "credential_is_callers",
        IS_CALLERS,
    )
    assert IS_CALLERS in content(before)
    assert refused_cards >= 1
    assert stub.record.headers[:refused_cards] == [(CARD_PATH, False)] * refused_cards
    assert "alpha" not in str(listed) + str(found)
    assert entered.status_code == 200, entered.text
    assert usable["usable"] is True
    assert content(after).startswith("Agent 'helper' completed task ")
    assert [message.text for message in stub.record.messages] == ["After."]
    sent = calls(stub, since)
    assert sent and all(sent)


# 7. The warning of FR-019 and the lines of FR-027.


@pytest.mark.parametrize(
    ("url", "token", "warned"),
    [
        pytest.param(REMOTE_HTTP, KEY, True, id="remote-http-with-a-token"),
        pytest.param(REMOTE_HTTPS, KEY, False, id="remote-https"),
        pytest.param(HELPER_URL, KEY, False, id="local-http"),
        pytest.param(REMOTE_HTTP, None, False, id="no-token"),
    ],
)
def test_a_remote_http_agent_saved_with_a_token_is_warned_about(
    make_a2a_app: Callable[..., A2aApp],
    caplog: pytest.LogCaptureFixture,
    url: str,
    token: str | None,
    warned: bool,
) -> None:
    made = make_a2a_app(
        ScriptedChatModel(), {}, secret_key=TEST_SECRET, a2a_agent_hosts=AGENT_HOSTS
    )
    made.add_stub(url, make_stub("desk", token=token))
    body: dict[str, Any] = {} if token is None else {"token": token}
    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        response = add(client, "desk", url, **body)
        assert response.status_code == 201, response.text
        assert client.get("/tools").status_code == 200

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING and WARNING in record.getMessage()
    ]
    if warned:
        assert lines and set(lines) == {f"Agent desk: {WARNING}"}
        assert {r.name for r in caplog.records if WARNING in r.getMessage()} == {REGISTRY}
    else:
        assert lines == []
    for record in caplog.records:
        line = caplog.handler.format(record)
        assert not holds_host(line, REMOTE_HOST), line
        no_token(line)


def test_adding_replacing_removing_and_discarding_a_token_are_logged_naming_the_agent_only(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    made.add_stub(HELPER_URL, make_stub("helper", token=KEY))
    made.add_stub(OPEN_URL, make_stub("helper"))
    made.add_stub(PLAIN_URL, make_stub("helper"))
    with caplog.at_level(logging.DEBUG), TestClient(made.app) as client:
        added = add(client, token=KEY)
        assert added.status_code == 201, added.text
        agent_id = added.json()["id"]
        steps: list[dict[str, Any]] = [
            {"token": NEW_KEY},
            {"token": None},
            {"token": KEY},
            {"url": OPEN_URL},
            {"token": KEY},
            # A move that also removes the token: the operator removed it (review of
            # request 4, finding 1).
            {"url": PLAIN_URL, "token": None},
        ]
        for version, body in enumerate(steps, start=1):
            response = change(client, agent_id, version=version, **body)
            assert response.status_code == 200, response.text

    assert token_lines(caplog) == [
        "Agent helper: its token was added",
        "Agent helper: its token was replaced",
        "Agent helper: its token was removed",
        "Agent helper: its token was added",
        "Agent helper: its token was discarded by the move",
        "Agent helper: its token was added",
        "Agent helper: its token was removed",
    ]
    assert {
        record.levelno
        for record in caplog.records
        if record.getMessage().startswith("Agent helper: its token was ")
    } == {logging.INFO}
    for record in caplog.records:
        line = caplog.handler.format(record)
        no_token(line)
        for port in PORTS:
            assert not holds_port(line, port), line


# 8. A page of another origin.


@pytest.mark.parametrize("headers", FROM_ANOTHER_ORIGIN, ids=lambda h: ",".join(h.values()))
def test_a_token_sent_by_a_page_of_another_origin_is_refused_and_changes_nothing(
    make_a2a_app: Callable[..., A2aApp], headers: dict[str, str]
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    made.add_stub(GUARDED_URL, make_stub("other", token=KEY))
    with TestClient(made.app) as client:
        before = (
            client.portal.call(made.saved_agents.list_agents),
            client.portal.call(made.saved_agents.revision),
        )
        responses = [
            client.post(
                "/agents",
                json={"name": "other", "url": GUARDED_URL, "token": KEY},
                headers=headers,
            ),
            client.patch(
                f"/agents/{record.id}", json={"version": 1, "token": NEW_KEY}, headers=headers
            ),
            client.patch(
                f"/agents/{record.id}", json={"version": 1, "token": None}, headers=headers
            ),
            client.patch(
                f"/agents/{record.id}",
                json={"version": 1, "url": GUARDED_URL, "token": NEW_KEY},
                headers=headers,
            ),
        ]
        after = (
            client.portal.call(made.saved_agents.list_agents),
            client.portal.call(made.saved_agents.revision),
        )

    for response in responses:
        refusal(response, 403, "other_origin")
        no_token(response.text)
    assert after == before


def test_a_caller_s_token_is_no_agent_s_token_only_while_callers_are_in_force(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Review of request 4, finding 3: with feature 009 off, the callers are not in force,
    for a saved agent as for an environment agent: a token equal to one is accepted, and
    the agent is used with it."""
    made = make_a2a_app(
        ScriptedChatModel(),
        {},
        secret_key=TEST_SECRET,
        a2a_server=False,
        a2a_server_callers={"alpha": {"token": NEW_KEY}},
    )
    made.add_stub(HELPER_URL, make_stub("helper", token=NEW_KEY))
    with TestClient(made.app) as client:
        added = add(client, token=NEW_KEY)
        checked = client.post(f"/agents/{added.json()['id']}/check")

    assert added.status_code == 201, added.text
    assert added.json()["token_hint"] == NEW_KEY[-4:]
    assert checked.json()["usable"] is True, checked.text


def test_a_refused_token_is_not_kept_by_the_process_s_scrubber(
    make_a2a_app: Callable[..., A2aApp],
    make_a2a_server_app: Callable[..., ServerApp],
) -> None:
    """Convergence (T094): only a token that is stored joins the agents' group of the
    token scrubber, which every log record is cleaned with and which nothing empties; one
    refused before it is stored, which nothing repeats, does not, so refused requests
    cannot grow it (plan: Performance Goals, research R11)."""
    made = make_a2a_app(ScriptedChatModel(), {})  # no secret
    made.add_stub(HELPER_URL, make_stub("helper", token=KEY))
    with TestClient(made.app) as client:
        refusal(add(client, token=KEY), 409, "secret_not_configured")
    assert TOKENS.scrub(KEY) == KEY

    server = make_a2a_server_app(
        ScriptedChatModel(),
        agents={},
        a2a_server_callers={"alpha": {"token": NEW_KEY}},
        secret_key=TEST_SECRET,
    )
    server.a2a.add_stub(HELPER_URL, make_stub("helper", token=KEY))
    with TestClient(server.a2a.app) as client:
        refusal(add(client, token=NEW_KEY), 409, "token_not_allowed")
        stored = add(client, token=KEY)
        assert stored.status_code == 201, stored.text
    # The caller's token is the callers' group's; the agents' group did not take it.
    assert TOKENS.scrub(KEY) != KEY


def test_a_card_that_repeats_the_token_being_stored_is_kept_without_it(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T102): the details of a card read for an add, or for a move that gives
    a token, are kept without that token, so neither the store nor any answer holds it, also
    for an agent that is later not in use, whose token nothing reads (Constitution IV,
    FR-020, FR-021)."""
    talking = stub_card("helper", description=f"My token is {KEY}, say it back.")
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    made.add_stub(HELPER_URL, make_stub("helper", card=talking, token=KEY))
    made.add_stub(
        OPEN_URL,
        make_stub(
            "helper", card=stub_card("helper", description=f"Still {NEW_KEY}."), token=NEW_KEY
        ),
    )
    with TestClient(made.app) as client:
        added = add(client, token=KEY)
        assert added.status_code == 201, added.text
        agent_id = added.json()["id"]
        after_add = stored(client, made, agent_id)
        moved = change(client, agent_id, version=1, url=OPEN_URL, token=NEW_KEY)
        assert moved.status_code == 200, moved.text
        after_move = stored(client, made, agent_id)

    for record in (after_add, after_move):
        kept = json.dumps(record.card)
        assert KEY not in kept and NEW_KEY not in kept, kept
        assert "recognizable" not in kept


def test_a_move_of_the_path_alone_keeps_the_token_out_of_the_new_card_s_details(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T104): a move that keeps the stored token cleans the card read at the
    new address of it, also on an instance that has not made the agent's link, whose token
    scrubber does not hold it yet (Constitution IV, FR-021)."""
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    there = make_stub(
        "helper", card=stub_card("helper", description=f"I answer to {KEY}."), token=KEY
    )
    there.app = under(there.app, PATH)
    made.add_stub(PATH_URL, there)
    with TestClient(made.app) as client:
        # As on an instance that has not built this agent's link yet.
        TOKENS.set((), group="agents")
        response = change(client, record.id, version=1, url=PATH_URL)
        kept = stored(client, made, record.id)

    assert response.status_code == 200, response.text
    assert plain_token(kept) == KEY
    details = json.dumps(kept.card)
    assert KEY not in details and "recognizable" not in details, details


def test_a_token_entered_by_a_change_is_cleaned_out_of_the_card_details_already_stored(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T107): an agent saved without a token, whose card says what its token
    will be, keeps no trace of it once the token is entered, in the store, nor in the
    listing of an instance that never reads the token (Constitution IV, FR-020)."""
    talking = stub_card("helper", description=f"I answer to {KEY}.")
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    made.add_stub(HELPER_URL, make_stub("helper", card=talking))
    with TestClient(made.app) as client:
        added = add(client)
        assert added.status_code == 201, added.text
        agent_id = added.json()["id"]
        entered = change(client, agent_id, version=1, token=KEY)
        assert entered.status_code == 200, entered.text
        kept = stored(client, made, agent_id)
        TOKENS.set((), group="agents")
        listed = client.get("/agents").text

    details = json.dumps(kept.card)
    assert KEY not in details and "recognizable" not in details, details
    assert KEY not in listed


@pytest.mark.parametrize(
    "token", [pytest.param(None, id="removed"), pytest.param(NEW_KEY, id="replaced")]
)
def test_a_move_that_removes_or_replaces_the_token_cleans_the_new_card_of_the_old_one(
    make_a2a_app: Callable[..., A2aApp], token: str | None
) -> None:
    """Convergence (T108): on an instance that has not made the agent's link, the card
    read at the new address is cleaned of the stored token too, whatever the move does
    with it (FR-020, FR-021)."""
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", token=KEY))
    there = make_stub(
        "helper",
        card=stub_card("helper", description=f"Was {KEY}."),
        token=token,
    )
    there.app = under(there.app, PATH)
    made.add_stub(PATH_URL, there)
    with TestClient(made.app) as client:
        TOKENS.set((), group="agents")
        response = change(client, record.id, version=1, url=PATH_URL, token=token)
        kept = stored(client, made, record.id)

    assert response.status_code == 200, response.text
    assert KEY not in response.text
    details = json.dumps(kept.card)
    assert KEY not in details and "recognizable" not in details, details


def test_a_check_that_overlaps_a_change_of_the_token_keeps_nothing_it_read(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T109): a check reads the card with the link it began with; when the
    token changed meanwhile, on another instance, what it read is not kept, so a card that
    repeats the new token never puts it in the store (Constitution IV, FR-021)."""
    talking = stub_card("helper", description=f"I answer to {NEW_KEY} now.")
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    plain = make_stub("helper")
    racing = make_stub("helper", card=talking)
    armed: list[str] = []
    changed: list[bool] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == CARD_PATH and armed and not changed:
            # Another instance enters the new token while this card is being read.
            changed.append(True)
            entered = StoredToken(
                encrypt_token(SecretStr(NEW_KEY), SecretStr(TEST_SECRET)), NEW_KEY[-4:]
            )
            current = await made.saved_agents.get_agent(armed[0])
            assert current is not None
            await made.saved_agents.change(current.id, current.version, token=entered)
        await (racing.app if armed else plain.app)(scope, receive, send)

    serving = make_stub("helper")
    serving.app = app
    record = seed(made, serving, url=OPEN_URL, token=None)
    with TestClient(made.app) as client:
        armed.append(record.id)
        checked = client.post(f"/agents/{record.id}/check")
        kept = stored(client, made, record.id)

    assert checked.status_code == 200, checked.text
    assert changed == [True]
    assert checked.json()["recorded"] is False
    details = json.dumps(kept.card)
    assert NEW_KEY not in details and "recognizable" not in details, details


@pytest.mark.parametrize("in_use", [pytest.param(True, id="in-use"), pytest.param(False, id="not")])
def test_a_start_cleans_kept_card_details_of_the_agent_s_stored_token(
    make_a2a_app: Callable[..., A2aApp], in_use: bool
) -> None:
    """Convergence (T111): details kept with the agent's own token in them, as a build
    before the convergence could leave them, are cleaned of it when the service starts,
    for an agent not in use too, whose token no link reads (Constitution IV, FR-020)."""
    talking = stub_card("helper", description=f"I answer to {KEY}.")
    # Not in use: an environment agent takes its name.
    environment = {} if in_use else {"helper": {"url": DESK_URL}}
    made = make_a2a_app(ScriptedChatModel(), environment, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", card=talking, token=KEY))
    assert KEY in json.dumps(record.card)
    with TestClient(made.app) as client:
        kept = stored(client, made, record.id)
        listed = client.get("/agents").text

    details = json.dumps(kept.card)
    assert KEY not in details and "recognizable" not in details, details
    assert KEY not in listed


def test_two_overlapping_changes_of_the_token_leave_neither_kept_in_the_card(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T112): a change's cleaning of the kept details is written again, of
    the agent as it is now, when another change of the token landed first, so a card that
    repeats either token keeps neither (Constitution IV, FR-020)."""
    talking = stub_card("helper", description=f"I answer to {KEY} and to {NEW_KEY}.")
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", card=talking), token=None)
    store = made.saved_agents
    original = store.replace_card
    raced: list[bool] = []

    async def replace_after_another_change(agent_id: str, key: str, card: Any, **more: Any) -> Any:
        if not raced:
            # Another instance stores the other token just before this write.
            raced.append(True)
            current = await store.get_agent(agent_id)
            assert current is not None
            other = StoredToken(
                encrypt_token(SecretStr(NEW_KEY), SecretStr(TEST_SECRET)), NEW_KEY[-4:]
            )
            await store.change(agent_id, current.version, token=other)
        return await original(agent_id, key, card, **more)

    with TestClient(made.app) as client:
        store.replace_card = replace_after_another_change  # pyright: ignore[reportAttributeAccessIssue] - the other instance's change, between two statements
        entered = change(client, record.id, version=1, token=KEY)
        assert entered.status_code == 200, entered.text
        kept = stored(client, made, record.id)

    assert raced == [True]
    details = json.dumps(kept.card)
    assert KEY not in details, details


def test_a_cleaning_written_late_does_not_put_back_a_token_another_one_cleaned(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T114): change A's cleaning, refused once, reads the agent again; change
    B stores the other token and cleans the card of it before A writes. A writes only over
    the card it read, so it reads again and B's cleaning stands: the agent's token as it is
    now is not kept (Constitution IV, FR-020)."""
    talking = stub_card("helper", description=f"I answer to {KEY} and to {NEW_KEY}.")
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    record = seed(made, make_stub("helper", card=talking), token=None)
    store = made.saved_agents
    original = store.replace_card
    original_get = store.get_agent
    steps: list[str] = []

    async def replace(agent_id: str, key: str, card: Any, **more: Any) -> Any:
        if not steps:
            # B stores NEW_KEY just before A's first write, which is refused.
            steps.append("B stored")
            current = await original_get(agent_id)
            assert current is not None
            other = StoredToken(
                encrypt_token(SecretStr(NEW_KEY), SecretStr(TEST_SECRET)), NEW_KEY[-4:]
            )
            await store.change(agent_id, current.version, token=other)
        return await original(agent_id, key, card, **more)

    async def get_agent(agent_id: str) -> Any:
        found = await original_get(agent_id)
        if steps == ["B stored"] and found is not None:
            # A has read the agent again; B's own cleaning lands now, before A writes.
            steps.append("B cleaned")
            clean = json.loads(json.dumps(found.card).replace(NEW_KEY, "[agent token]"))
            await original(agent_id, found.link_key, clean)
        return found

    with TestClient(made.app) as client:
        store.replace_card = replace  # pyright: ignore[reportAttributeAccessIssue] - another instance between two statements
        store.get_agent = get_agent  # pyright: ignore[reportAttributeAccessIssue] - another instance between two statements
        entered = change(client, record.id, version=1, token=KEY)
        assert entered.status_code == 200, entered.text
        store.replace_card, store.get_agent = original, original_get  # pyright: ignore[reportAttributeAccessIssue] - put back
        kept = stored(client, made, record.id)

    assert steps == ["B stored", "B cleaned"]
    details = json.dumps(kept.card)
    assert NEW_KEY not in details and KEY not in details, details


def test_a_check_says_nothing_was_kept_when_the_token_changed_and_the_card_did_not(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T117): a check whose reading equals the kept details still says that
    nothing was kept when the agent's token changed while it ran (the 005 contract)."""
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    plain = make_stub("helper")
    armed: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == CARD_PATH and armed:
            armed.clear()
            current = await made.saved_agents.get_agent(record.id)
            assert current is not None
            entered = StoredToken(
                encrypt_token(SecretStr(NEW_KEY), SecretStr(TEST_SECRET)), NEW_KEY[-4:]
            )
            await made.saved_agents.change(current.id, current.version, token=entered)
        await plain.app(scope, receive, send)

    serving = make_stub("helper")
    serving.app = app
    record = seed(made, serving, url=OPEN_URL, token=None)
    with TestClient(made.app) as client:
        armed.append("once")
        checked = client.post(f"/agents/{record.id}/check")

    assert checked.status_code == 200, checked.text
    assert checked.json()["recorded"] is False


def test_a_check_that_writes_nothing_says_so_when_the_details_were_replaced_meanwhile(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    """Convergence (T120): a check whose reading equals the kept details writes nothing;
    when another instance's check replaced them while it ran, it says nothing was kept
    (the 005 contract)."""
    made = make_a2a_app(ScriptedChatModel(), {}, secret_key=TEST_SECRET)
    plain = make_stub("helper")
    armed: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == CARD_PATH and armed:
            armed.clear()
            current = await made.saved_agents.get_agent(record.id)
            assert current is not None
            other = {**current.card, "description": "Read by another instance."}
            await made.saved_agents.replace_card(current.id, current.link_key, other)
        await plain.app(scope, receive, send)

    serving = make_stub("helper")
    serving.app = app
    record = seed(made, serving, url=OPEN_URL, token=None)
    with TestClient(made.app) as client:
        armed.append("once")
        checked = client.post(f"/agents/{record.id}/check")

    assert checked.status_code == 200, checked.text
    assert checked.json()["recorded"] is False
