"""The stand-in agent's card options that feature 005's card tests rely on (005 T003).

These check the test tooling itself: what ``tests/a2a_stub.py`` serves where a card would be.
"""

import gzip
import json
from typing import Any

import httpx
import pytest
from a2a.server.request_handlers.response_helpers import agent_card_to_dict

from tests.a2a_stub import CARD_PATH, ELSEWHERE, StubAgent, make_stub, stub_card
from tests.asgi_stream import StreamingASGITransport


async def served(stub: StubAgent, **headers: str) -> tuple[int, httpx.Headers, bytes]:
    """The status, the headers, and the body as sent, without decoding it."""
    transport = StreamingASGITransport(stub.app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:9999") as client,
        client.stream("GET", CARD_PATH, headers=headers) as response,
    ):
        body = b"".join([chunk async for chunk in response.aiter_raw()])
        return response.status_code, response.headers, body


def card_of(body: bytes) -> dict[str, Any]:
    return json.loads(body)


async def test_the_usual_card_is_unchanged() -> None:
    status, headers, body = await served(make_stub("usual"))
    card = card_of(body)
    assert status == 200
    # Served by the SDK's own route, as before: with its ETag, and not compressed.
    assert headers["etag"]
    assert "content-encoding" not in headers
    assert card == agent_card_to_dict(stub_card("usual"))
    assert (card["name"], card["version"]) == ("Stub Agent usual", "1.0.0")
    assert card["description"] == "A stand-in agent for Freyja's tests."
    assert [(skill["id"], skill["name"], skill["tags"]) for skill in card["skills"]] == [
        ("echo", "Echo", ["test"]),
        ("report", "Report", ["test"]),
    ]


async def test_a_card_can_have_many_skills_many_tags_and_long_texts() -> None:
    large = stub_card("large", skill_count=60, tag_count=70, text_length=3000)
    _, _, body = await served(make_stub("large", card=large))
    card = card_of(body)
    assert len(card["skills"]) == 60
    assert {len(skill["tags"]) for skill in card["skills"]} == {70}
    texts = [card["name"], card["description"], card["version"]]
    texts += [skill[key] for skill in card["skills"] for key in ("name", "description")]
    assert {len(text) for text in texts} == {3000}
    assert card["name"].startswith("Stub Agent large")


async def test_a_card_can_have_fewer_skills_than_usual() -> None:
    _, _, one = await served(make_stub("one", card=stub_card("one", skill_count=1)))
    assert [skill["id"] for skill in card_of(one)["skills"]] == ["echo"]
    assert list(stub_card("none", skill_count=0).skills) == []
    assert list(stub_card("none", skills=False, skill_count=5).skills) == []
    assert [list(skill.tags) for skill in stub_card("bare", tag_count=0).skills] == [[], []]


def test_a_text_length_pads_or_cuts_to_exactly_that_many_characters() -> None:
    assert stub_card("x", text_length=5).name == "Stub "
    assert stub_card("x", text_length=20).name == "Stub Agent x".ljust(20, "x")


@pytest.mark.parametrize("option", ["skill_count", "tag_count", "text_length"])
def test_a_negative_size_is_refused(option: str) -> None:
    with pytest.raises(ValueError, match=option):
        sizes: dict[str, Any] = {option: -1}
        stub_card("x", **sizes)


async def test_any_bytes_can_be_served_where_the_card_would_be() -> None:
    status, _, body = await served(make_stub("big", card_body=b"x" * 1_100_000))
    assert (status, len(body)) == (200, 1_100_000)
    status, _, body = await served(make_stub("other", card_body=b"not a card"))
    assert (status, body) == (200, b"not a card")
    status, _, body = await served(make_stub("none", card_body=b"", card_status=404))
    assert (status, body) == (404, b"")
    # A status alone keeps the card as the body.
    status, _, body = await served(make_stub("down", card_status=503))
    assert status == 503
    assert card_of(body) == agent_card_to_dict(stub_card("down"))


async def test_a_body_can_be_sent_with_no_length_announced() -> None:
    status, headers, body = await served(make_stub("big", card_body=b"x" * 1_100_000))
    assert headers["content-length"] == "1100000"
    stub = make_stub("big", card_body=b"x" * 1_100_000, card_chunked=True)
    status, headers, body = await served(stub)
    assert status == 200
    assert "content-length" not in headers
    assert body == b"x" * 1_100_000


def test_options_that_cannot_be_served_together_are_refused() -> None:
    with pytest.raises(ValueError, match="card_encoding"):
        make_stub("x", card_encoding="br")
    options: list[dict[str, Any]] = [
        {"card_body": b"x"},
        {"card_status": 404},
        {"card_encoding": "gzip"},
    ]
    for option in options:
        with pytest.raises(ValueError, match="redirect_card_to"):
            make_stub("x", redirect_card_to=ELSEWHERE, **option)
    with pytest.raises(ValueError, match="redirect_card_to"):
        make_stub("x", redirect_card_to=ELSEWHERE, card_chunked=True)


async def test_a_card_can_be_served_compressed_whatever_was_asked() -> None:
    status, headers, body = await served(
        make_stub("zip", card_encoding="gzip"), **{"accept-encoding": "identity"}
    )
    assert status == 200
    assert headers["content-encoding"] == "gzip"
    assert card_of(gzip.decompress(body))["name"] == "Stub Agent zip"

    # A small body on the wire that is large once decoded, for the size limit's test.
    stub = make_stub("bomb", card_body=b" " * 5_000_000, card_encoding="gzip")
    _, _, body = await served(stub)
    assert len(body) < 10_000
    assert len(gzip.decompress(body)) == 5_000_000


async def test_a_stand_in_with_another_card_body_still_answers_messages() -> None:
    """Only the card route changes: the JSON-RPC endpoint is where the card says it is."""
    stub = make_stub("still", card_body=b"not a card")
    transport = StreamingASGITransport(stub.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:9999") as client:
        response = await client.post("/", json={"jsonrpc": "2.0", "id": 1, "method": "nope"})
    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32601


# Feature 006 (T025): a token the stand-in requires, and the places a client must not follow.
ALPHA = "sk-recognizable-key-0001"
BETA = "sk-recognizable-other-0002"


def call(method: str = "nope") -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "method": method}


def send(text: str) -> dict[str, Any]:
    message = {"messageId": "m-1", "role": "ROLE_USER", "parts": [{"text": text}]}
    return {**call("SendMessage"), "params": {"message": message}}


async def posted(
    stub: StubAgent, body: dict[str, Any], authorization: str | None = None
) -> httpx.Response:
    transport = StreamingASGITransport(stub.app)
    headers = {"A2A-Version": "1.0"}
    if authorization is not None:
        headers["Authorization"] = authorization
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:9999") as client:
        response = await client.post("/", json=body, headers=headers)
        await response.aread()
        return response


async def test_a_token_makes_the_card_require_a_bearer_scheme() -> None:
    status, _, body = await served(make_stub("locked", token=ALPHA))
    card = card_of(body)
    assert status == 200
    assert card["securitySchemes"]["bearer"]["httpAuthSecurityScheme"]["scheme"] == "bearer"
    assert card["securityRequirements"] == [{"schemes": {"bearer": {}}}]
    # A card passed in is copied, not changed.
    given = stub_card("given")
    make_stub("given", card=given, token=ALPHA)
    assert not given.security_requirements


async def test_a_json_rpc_request_needs_the_exact_bearer_token() -> None:
    stub = make_stub("locked", token=ALPHA)
    missing = await posted(stub, call())
    wrong = await posted(stub, call(), f"Bearer {BETA}")
    bare = await posted(stub, call(), ALPHA)
    right = await posted(stub, call(), f"Bearer {ALPHA}")
    for refused in (missing, wrong, bare):
        assert refused.status_code == 401
        assert ALPHA not in refused.text
        assert BETA not in refused.text
    assert right.status_code == 200
    assert right.json()["error"]["code"] == -32601
    assert stub.record.headers == [("/", False), ("/", True), ("/", True), ("/", True)]
    assert stub.record.authorized == [("/", False), ("/", False), ("/", False), ("/", True)]
    assert ALPHA not in repr(stub.record)


async def test_the_card_needs_the_token_only_with_card_token() -> None:
    open_card = make_stub("open-card", token=ALPHA)
    assert (await served(open_card))[0] == 200
    locked = make_stub("locked-card", token=ALPHA, card_token=True)
    assert (await served(locked))[0] == 401
    status, _, body = await served(locked, authorization=f"Bearer {ALPHA}")
    assert status == 200
    assert card_of(body)["name"] == "Stub Agent locked-card"
    assert locked.record.headers == [(CARD_PATH, False), (CARD_PATH, True)]
    assert locked.record.authorized == [(CARD_PATH, False), (CARD_PATH, True)]
    with pytest.raises(ValueError, match="card_token"):
        make_stub("x", card_token=True)


async def test_every_request_is_recorded_without_a_token_required() -> None:
    stub = make_stub("open")
    await served(stub, authorization=f"Bearer {ALPHA}")
    response = await posted(stub, call())
    assert response.status_code == 200
    assert stub.record.headers == [(CARD_PATH, True), ("/", False)]
    assert stub.record.authorized == [(CARD_PATH, False), ("/", False)]


async def test_the_json_rpc_route_can_redirect() -> None:
    response = await posted(make_stub("moved", redirect_rpc_to=ELSEWHERE), call())
    assert response.status_code == 307
    assert response.headers["location"] == ELSEWHERE


async def test_the_card_can_name_another_host_or_scheme() -> None:
    def interface(stub: StubAgent) -> str:
        return stub.card.supported_interfaces[0].url

    assert interface(make_stub("host", card_host="elsewhere.example")) == (
        "http://elsewhere.example:9999/"
    )
    assert interface(make_stub("scheme", card_scheme="https")) == "https://127.0.0.1:9999/"
    both = make_stub("both", card_host="elsewhere.example", card_scheme="https")
    _, _, body = await served(both)
    assert card_of(body)["supportedInterfaces"][0]["url"] == "https://elsewhere.example:9999/"
    # The stand-in still answers where it is reached.
    assert (await posted(both, call())).status_code == 200


async def test_repeat_token_puts_the_token_in_a_reply_a_status_and_an_error() -> None:
    stub = make_stub("parrot", token=ALPHA, repeat_token=True)
    reply = await posted(stub, send("hello"), f"Bearer {ALPHA}")
    task = reply.json()["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert ALPHA in task["artifacts"][0]["parts"][0]["text"]
    said = [part["text"] for entry in task["history"] for part in entry["parts"]]
    assert f"Working on it. Token: {ALPHA}" in said

    failed = await posted(stub, send("fail now"), f"Bearer {ALPHA}")
    status = failed.json()["result"]["task"]["status"]
    assert status["state"] == "TASK_STATE_FAILED"
    assert ALPHA in status["message"]["parts"][0]["text"]

    quiet = make_stub("quiet", token=ALPHA)
    reply = await posted(quiet, send("hello"), f"Bearer {ALPHA}")
    assert ALPHA not in reply.text
