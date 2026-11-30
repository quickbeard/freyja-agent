"""Saved and environment agents at a remote address (feature 006, FR-002, FR-004, FR-005;
SC-007; tasks T007).

An agent is accepted at an address on this machine, as before, or at a host and port the
deployment lists in ``FREYJA_A2A_AGENT_HOSTS``. An add or a move anywhere else is refused
before anything is requested. A saved agent whose host is no longer listed at a start is not
in use. Every agent is the stand-in, inside the test process, where any host reaches it.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from freyja_agent.config import NOT_PLACED
from freyja_agent.delegates.agent_registry import HOST_NOT_ALLOWED
from tests.a2a_stub import make_stub
from tests.conftest import A2aApp
from tests.fakes import ScriptedChatModel
from tests.test_agents_startup import REGISTRY, seed_task, task_state, tick, warnings

HOST = "remote-agents.example"
REMOTE_URL = f"https://{HOST}:9443"
LISTED = [f"{HOST}:9443"]


def add(client: TestClient, name: str, url: str) -> Any:
    return client.post("/agents", json={"name": name, "url": url})


def invalid_url(response: Any) -> str:
    """The sentence of a 422 on ``url``, the form every rule of an address answers in."""
    assert response.status_code == 422, response.text
    (error,) = response.json()["detail"]
    assert error["loc"] == ["body", "url"]
    return error["msg"]


def test_a_saved_agent_is_added_at_an_agent_host_and_kept_in_one_form(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, a2a_agent_hosts=LISTED)
    made.add_stub(REMOTE_URL, make_stub("remote"))
    with TestClient(made.app) as client:
        response = add(client, "remote", "https://REMOTE-agents.example.:9443/")
        (record,) = client.portal.call(made.saved_agents.list_agents)
    assert response.status_code == 201, response.text
    assert response.json()["url"] == record.url == REMOTE_URL
    assert record.destination == f"//{HOST}:9443"
    assert response.json()["state"] == "reachable"


@pytest.mark.parametrize(
    "url",
    [
        pytest.param(f"https://{HOST}:9444", id="another-port"),
        pytest.param("https://other.example:9443", id="another-host"),
        pytest.param(f"https://{HOST}", id="the-scheme-s-port"),
    ],
)
def test_an_add_elsewhere_is_refused_before_anything_is_requested(
    make_a2a_app: Callable[..., A2aApp], url: str
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, a2a_agent_hosts=LISTED)
    transport = made.add_stub(url, make_stub("remote"))
    with TestClient(made.app) as client:
        response = add(client, "remote", url)
        saved = client.portal.call(made.saved_agents.list_agents)
    assert invalid_url(response) == NOT_PLACED
    assert "example" not in response.text
    assert saved == []
    assert transport.requests == []


def test_with_no_agent_host_a_remote_add_is_refused_as_before(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {})
    transport = made.add_stub(REMOTE_URL, make_stub("remote"))
    with TestClient(made.app) as client:
        response = add(client, "remote", REMOTE_URL)
    assert "must be on this machine" in invalid_url(response)
    assert transport.requests == []


def test_a_move_elsewhere_is_refused_before_anything_is_requested_and_nothing_changes(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(
        ScriptedChatModel(), {}, a2a_agent_hosts=LISTED, saved={"remote": {"url": REMOTE_URL}}
    )
    record = made.saved["remote"]
    elsewhere = f"https://{HOST}:9444"
    transport = made.add_stub(elsewhere, make_stub("remote"))
    with TestClient(made.app) as client:
        response = client.patch(f"/agents/{record.id}", json={"version": 1, "url": elsewhere})
        kept = client.portal.call(made.saved_agents.get_agent, record.id)
    assert invalid_url(response) == NOT_PLACED
    assert kept == record
    assert transport.requests == []


def test_a_move_to_another_agent_host_reads_the_card_there(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    there = f"https://{HOST}:9445"
    made = make_a2a_app(
        ScriptedChatModel(),
        {},
        a2a_agent_hosts=[*LISTED, f"{HOST}:9445"],
        saved={"remote": {"url": REMOTE_URL}},
    )
    record = made.saved["remote"]
    transport = made.add_stub(there, make_stub("remote"))
    with TestClient(made.app) as client:
        response = client.patch(f"/agents/{record.id}", json={"version": 1, "url": there})
    assert response.status_code == 200, response.text
    assert response.json()["agent"]["url"] == there
    assert len(transport.requests) == 1  # the card, and nothing else


def test_a_local_and_a_remote_agent_on_the_same_port_and_path_are_two_places(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    local = "http://127.0.0.1:9443"
    made = make_a2a_app(
        ScriptedChatModel(), {}, a2a_agent_hosts=LISTED, saved={"near": {"url": local}}
    )
    made.add_stub(REMOTE_URL, make_stub("remote"))
    with TestClient(made.app) as client:
        response = add(client, "remote", REMOTE_URL)
    assert response.status_code == 201, response.text


def test_one_remote_address_written_two_ways_is_one_place(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(
        ScriptedChatModel(), {}, a2a_agent_hosts=LISTED, saved={"remote": {"url": REMOTE_URL}}
    )
    transport = made.transport_at(REMOTE_URL)
    with TestClient(made.app) as client:
        before = len(transport.requests)
        response = add(client, "again", "https://REMOTE-AGENTS.example.:9443")
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "address_taken"
    assert len(transport.requests) == before


def test_an_environment_agent_at_an_agent_host_is_used(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {"stub": {"url": REMOTE_URL}}, a2a_agent_hosts=LISTED)
    with TestClient(made.app) as client:
        catalog = client.get("/tools").json()
    (agent,) = catalog["agents"]
    assert (agent["name"], agent["reachable"]) == ("stub", True)
    assert HOST not in str(catalog)


def test_a_saved_agent_whose_host_is_no_longer_listed_is_not_in_use_until_it_is_again(
    make_a2a_app: Callable[..., A2aApp], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    made = make_a2a_app(ScriptedChatModel(), {}, saved={"remote": {"url": REMOTE_URL}})
    record = made.saved["remote"]
    seed_task(made, "remote", "task-1", ref=record.ref)
    with TestClient(made.app) as client:
        listed = {agent["name"]: agent for agent in client.get("/agents").json()["agents"]}
        tick(client, made)
        given_up = task_state(client, made, "remote", "task-1")
        checked = client.post(f"/agents/{record.id}/check")
        changed = client.patch(f"/agents/{record.id}", json={"version": 1, "approval": "none"})
    assert (listed["remote"]["state"], listed["remote"]["reason"]) == (
        "not_in_use",
        HOST_NOT_ALLOWED,
    )
    assert warnings(caplog, REGISTRY) == [f"Saved agent remote is not in use: {HOST_NOT_ALLOWED}"]
    assert HOST not in caplog.text
    assert given_up == "given_up"
    assert (checked.status_code, changed.status_code) == (409, 409)
    assert made.transport_at(REMOTE_URL).requests == []
    assert asyncio.run(made.saved_agents.get_agent(record.id)) == record

    # Started again with its host listed: the agent is in use as it was saved.
    restarted = make_a2a_app(
        ScriptedChatModel(),
        {},
        a2a_agent_hosts=LISTED,
        store=made.store,
        saved_agents=made.saved_agents,
        at=made.at,
    )
    with TestClient(restarted.app) as client:
        (link,) = restarted.runtime.agents
        state = client.get("/agents").json()["agents"][0]["state"]
    assert (link.source, link.ref) == ("saved", record.ref)
    assert state == "reachable"


def test_a_saved_agent_whose_host_is_not_listed_can_be_removed(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    made = make_a2a_app(ScriptedChatModel(), {}, saved={"remote": {"url": REMOTE_URL}})
    record = made.saved["remote"]
    with TestClient(made.app) as client:
        removed = client.delete(f"/agents/{record.id}", params={"version": 1})
        left = client.portal.call(made.saved_agents.list_agents)
    assert removed.status_code == 200, removed.text
    assert left == []


def test_an_environment_agent_at_a_remote_address_with_a_query_leads_there_and_not_here(
    make_a2a_app: Callable[..., A2aApp],
) -> None:
    # The saved form refuses a query, so where the entry leads is worked out apart; it keeps
    # its host (review of request 1).
    made = make_a2a_app(
        ScriptedChatModel(), {"desk": {"url": f"{REMOTE_URL}/a2a?k=1"}}, a2a_agent_hosts=LISTED
    )
    made.add_stub("http://127.0.0.1:9443", make_stub("near"))
    made.add_stub(f"{REMOTE_URL}/a2a", make_stub("far"))
    with TestClient(made.app) as client:
        near = add(client, "near", "http://127.0.0.1:9443")
        far = client.post("/agents", json={"name": "far", "url": f"{REMOTE_URL}/a2a"})
    assert near.status_code == 201, near.text
    assert far.status_code == 409, far.text
    assert far.json()["detail"]["code"] == "address_taken"


async def test_an_environment_entry_handed_over_without_settings_is_judged_at_start() -> None:
    from freyja_agent.config import A2aAgentConfig
    from freyja_agent.delegates.a2a_agents import AgentStartupError
    from freyja_agent.delegates.agent_registry import AgentRegistry
    from freyja_agent.runtime.saved_agents import InMemorySavedAgentStore

    registry = AgentRegistry(
        {"desk": A2aAgentConfig(url=REMOTE_URL)},
        saved=InMemorySavedAgentStore(),
        startup_timeout=1,
        call_timeout=1,
    )
    with pytest.raises(AgentStartupError) as refused:
        await registry.start()
    assert "desk" in str(refused.value) and HOST not in str(refused.value)


# Feature 006, T031 (FR-024, SC-008): whether a message to an agent pauses is decided by its
# own mode and the switch alone. A remote agent with a token pauses exactly as a local one.

from tests.nowhere import KEY  # noqa: E402 - the part's own helpers
from tests.test_a2a_handoff import DONE, handoff, run  # noqa: E402 - the part's own helpers


@pytest.mark.parametrize("read_only", [False, True], ids=["manual", "auto"])
def test_a_remote_agent_with_a_token_pauses_as_a_local_one(
    make_a2a_app: Callable[..., A2aApp], sse_events: Any, read_only: bool
) -> None:
    # A run that pauses does not come back to the model; one that runs reads "Done." after.
    near_call = handoff("To the near one.", agent="near", call_id="n1")
    far_call = handoff("To the far one.", agent="far", call_id="f1")
    script = [near_call, DONE, far_call, DONE] if read_only else [near_call, far_call]
    model = ScriptedChatModel(script=script)
    made = make_a2a_app(
        model,
        {
            "near": {"url": "http://127.0.0.1:9901", "read_only": read_only},
            "far": {"url": REMOTE_URL, "read_only": read_only, "token": KEY},
        },
        stubs={"far": make_stub("far", token=KEY)},
        a2a_agent_hosts=LISTED,
    )
    with TestClient(made.app) as client:
        if read_only:
            assert client.put("/agents/mode", json={"mode": "auto"}).status_code == 200
        near = run(client, "p-near", sse_events)
        far = run(client, "p-far", sse_events)
    ends = [events[-1][0] for events in (near, far)]
    assert ends == (["end", "end"] if read_only else ["interrupt", "interrupt"])
    assert len(made.stubs["far"].record.messages) == (1 if read_only else 0)
    if read_only:
        # The far one received its message with its token.
        assert any(authorized for _path, authorized in made.stubs["far"].record.authorized)
