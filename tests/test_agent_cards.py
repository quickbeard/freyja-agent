"""Reading an agent's card, and what is kept of it (feature 005, FR-002, FR-007, FR-016;
research R5). Stand-in agents are reached in the test process."""

import socket
import ssl
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, cast

import httpcore
import httpx
import pytest
from a2a.client.errors import A2AClientError
from a2a.client.transports.http_helpers import handle_http_exceptions
from a2a.types import AgentCard

from freyja_agent.delegates.addresses import ADDRESS, AddressScrubber
from freyja_agent.delegates.agent_cards import (
    SENTENCES,
    AgentCardSummary,
    CardCode,
    CardError,
    CardProblem,
    ProblemCode,
    Refusal,
    SkillSummary,
    card_details,
    cleaned,
    failure_code,
    read_card,
)
from freyja_agent.delegates.agent_transport import ForbiddenDestination
from tests.a2a_stub import ELSEWHERE, StubAgent, make_stub, stub_card
from tests.asgi_stream import StreamingASGITransport

URL = "http://127.0.0.1:9998"


def client_of(transport: httpx.AsyncBaseTransport) -> httpx.AsyncClient:
    """A client as a link builds it: no redirect followed, and a timeout of its own."""
    return httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=30)


async def read(stub: StubAgent, *, limit: float = 5) -> tuple[AgentCard, StreamingASGITransport]:
    transport = StreamingASGITransport(stub.app)
    async with client_of(transport) as http:
        return await read_card(http, URL, limit=limit), transport


async def problem_of(
    stub: StubAgent, *, limit: float = 5, prepare: Callable[[StreamingASGITransport], object] = id
) -> tuple[CardProblem, StreamingASGITransport]:
    transport = StreamingASGITransport(stub.app)
    prepare(transport)
    async with client_of(transport) as http:
        with pytest.raises(CardError) as raised:
            await read_card(http, URL, limit=limit)
    error = raised.value
    # Nothing a library said rides along, as a cause or as a context: it repeats the address.
    assert error.__cause__ is None
    assert error.__context__ is None
    assert str(error) == error.problem.message
    return error.problem, transport


async def test_a_usable_card_is_returned_after_one_request() -> None:
    card, transport = await read(make_stub("stub"))
    assert card.name == "Stub Agent stub"
    (request,) = transport.requests
    assert (request.method, request.host, request.port) == ("GET", "127.0.0.1", 9998)
    assert request.path == "/.well-known/agent-card.json"
    assert request.headers["accept-encoding"] == "identity"


async def test_the_card_is_asked_for_under_the_address_whatever_its_path() -> None:
    transport = StreamingASGITransport(make_stub("stub").app)
    async with client_of(transport) as http:
        with pytest.raises(CardError):
            await read_card(http, f"{URL}/agents/one/", limit=5)
    assert [r.path for r in transport.requests] == ["/agents/one/.well-known/agent-card.json"]


async def test_a_card_that_names_no_kind_of_input_is_usable() -> None:
    card, _ = await read(make_stub("stub", card=stub_card("stub", input_modes=())))
    assert list(card.default_input_modes) == []


def down(transport: StreamingASGITransport) -> None:
    transport.down = True


def hang(transport: StreamingASGITransport) -> None:
    transport.hang = True


async def test_nothing_answering_is_no_answer() -> None:
    problem, _ = await problem_of(make_stub("stub"), prepare=down)
    assert problem == CardProblem("no_answer", "Nothing answered at the address.")


async def test_an_agent_that_never_answers_ends_at_the_limit() -> None:
    began = time.monotonic()
    problem, _ = await problem_of(make_stub("stub"), limit=0.3, prepare=hang)
    assert time.monotonic() - began < 3
    assert problem == CardProblem("timeout", "The agent did not answer within 0.3 seconds.")


# Feature 006: 401 and 403 are a card that asks for a credential (``card_needs_credential``).
@pytest.mark.parametrize("status", [404, 500, 204])
async def test_an_answer_that_is_no_card_is_no_card(status: int) -> None:
    problem, _ = await problem_of(make_stub("stub", card_body=b"", card_status=status))
    assert problem == CardProblem(
        "no_card", "Something answered at the address, but it served no agent card."
    )


@pytest.mark.parametrize(
    "body",
    [
        b"not a card",
        b"[1, 2, 3]",
        b'"a string"',
        b'{"name": 7}',
        b'{"skills": "none"}',
        b"\xff\xfe",
    ],
    ids=["text", "list", "string", "wrong-type", "wrong-shape", "not-utf8"],
)
async def test_a_body_that_is_no_card_is_unreadable(body: bytes) -> None:
    problem, _ = await problem_of(make_stub("stub", card_body=body))
    assert problem == CardProblem("unreadable", "The agent's card could not be read.")


async def test_a_redirect_is_not_followed() -> None:
    target = "http://elsewhere.example/.well-known/agent-card.json"
    problem, transport = await problem_of(make_stub("stub", redirect_card_to=target))
    assert problem == CardProblem(
        "redirect", "The address answered with a redirect, which is not followed."
    )
    assert [r.host for r in transport.requests] == ["127.0.0.1"]


async def test_a_redirect_is_not_followed_by_a_client_that_follows_them() -> None:
    target = "http://elsewhere.example/.well-known/agent-card.json"
    transport = StreamingASGITransport(make_stub("stub", redirect_card_to=target).app)
    async with httpx.AsyncClient(transport=transport, follow_redirects=True) as http:
        with pytest.raises(CardError) as raised:
            await read_card(http, URL, limit=5)
    assert raised.value.code == "redirect"
    assert [r.host for r in transport.requests] == ["127.0.0.1"]


async def test_an_answer_that_is_not_modified_is_no_card() -> None:
    problem, _ = await problem_of(make_stub("stub", card_body=b"", card_status=304))
    assert problem.code == "no_card"


async def test_a_card_larger_than_one_megabyte_is_too_large() -> None:
    sentence = "The agent's card is larger than one megabyte."
    announced, _ = await problem_of(make_stub("stub", card_body=b" " * 1_100_000))
    assert announced == CardProblem("too_large", sentence)
    unannounced, _ = await problem_of(
        make_stub("stub", card_body=b" " * 1_100_000, card_chunked=True)
    )
    assert unannounced == CardProblem("too_large", sentence)
    # Exactly one megabyte of a body that is no card is read, and found unreadable.
    at_the_limit, _ = await problem_of(make_stub("stub", card_body=b" " * (1024 * 1024)))
    assert at_the_limit.code == "unreadable"


class CountingTransport(httpx.AsyncBaseTransport):
    """Serves an endless body with no length announced, and counts what was taken of it."""

    def __init__(self) -> None:
        self.taken = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        async def body() -> AsyncIterator[bytes]:
            while True:
                self.taken += 64 * 1024
                yield b" " * (64 * 1024)

        return httpx.Response(200, content=body(), request=request)


async def test_the_read_stops_once_one_megabyte_has_arrived() -> None:
    transport = CountingTransport()
    async with client_of(transport) as http:
        with pytest.raises(CardError) as raised:
            await read_card(http, URL, limit=5)
    assert raised.value.code == "too_large"
    assert transport.taken <= 1024 * 1024 + 2 * 64 * 1024


async def test_a_compressed_card_is_not_decoded() -> None:
    problem, _ = await problem_of(make_stub("stub", card_encoding="gzip"))
    assert problem.code == "unreadable"
    # A small body that would be five megabytes once decoded is refused the same way.
    bomb = make_stub("stub", card_body=b" " * 5_000_000, card_encoding="gzip")
    problem, _ = await problem_of(bomb)
    assert problem.code == "unreadable"


@pytest.mark.parametrize(
    ("card", "code", "sentence"),
    [
        (
            stub_card("stub", security=True, security_kind="api_key"),
            "auth_required",
            "The agent asks for a kind of credential Freyja does not have.",
        ),
        (
            stub_card("stub", input_modes=("image/png",)),
            "no_text",
            "The agent's card does not accept text messages.",
        ),
        (
            stub_card("stub", binding="HTTP+JSON"),
            "no_interface",
            "The agent's card offers no JSON-RPC interface.",
        ),
    ],
    ids=["authentication", "no-text", "no-json-rpc"],
)
async def test_a_card_freyja_cannot_use_says_which_check_failed(
    card: AgentCard, code: CardCode, sentence: str
) -> None:
    problem, _ = await problem_of(make_stub("stub", card=card))
    assert problem == CardProblem(code, sentence)


class Failing(httpx.AsyncBaseTransport):
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise self.error


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx.ConnectError("All connection attempts failed"), "no_answer"),
        (httpx.ConnectTimeout("timed out"), "timeout"),
        (httpx.ReadTimeout("timed out"), "timeout"),
        (
            httpx.RemoteProtocolError("Server disconnected without sending a response."),
            "unreadable",
        ),
        (httpx.ReadError("[Errno 104] Connection reset by peer ('127.0.0.1', 9998)"), "unreadable"),
        (RuntimeError("something else, at http://127.0.0.1:9998"), "unreadable"),
    ],
    ids=["refused", "connect-timeout", "read-timeout", "disconnected", "reset", "anything-else"],
)
async def test_whatever_the_read_meets_is_one_of_the_nine(error: Exception, code: str) -> None:
    async with client_of(Failing(error)) as http:
        with pytest.raises(CardError) as raised:
            await read_card(http, URL, limit=5)
    assert raised.value.code == code
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert "9998" not in str(raised.value)


def test_no_sentence_holds_an_address_or_anything_an_agent_said() -> None:
    # Nine since feature 005, and feature 006's `credential_missing`, the six of its request 3
    # (research R10), and the two of its request 4, a stored token that cannot be presented.
    assert len(SENTENCES) == 18
    for code in SENTENCES:
        message = SENTENCES[code].format(seconds=20)
        assert message.endswith(".")
        for part in ("http", "127.0.0.1", "localhost", "9998", "{", "}"):
            assert part not in message
    assert (
        CardProblem.of("timeout", seconds=20).message
        == "The agent did not answer within 20 seconds."
    )
    assert (
        CardProblem.of("timeout", seconds=2.5).message
        == "The agent did not answer within 2.5 seconds."
    )


# The card details: what is kept, shown, and used to describe an agent's tools.


def details(card: AgentCard, scrubber: AddressScrubber | None = None) -> AgentCardSummary:
    return card_details(card, (scrubber or AddressScrubber()).scrub)


def test_a_card_within_the_limits_is_kept_whole() -> None:
    kept = details(stub_card("stub"))
    assert kept == AgentCardSummary.from_card(stub_card("stub"))
    assert kept.cut is False
    assert AgentCardSummary.from_dict(kept.to_dict()) == kept


def test_each_text_is_cut_to_two_thousand_characters() -> None:
    kept = details(stub_card("stub", text_length=3000))
    texts = [kept.name, kept.description, kept.version]
    texts += [text for skill in kept.skills for text in (skill.name, skill.description)]
    assert {len(text) for text in texts} == {2000}
    assert kept.name.startswith("Stub Agent stub")
    assert kept.cut is True
    exactly = details(stub_card("stub", text_length=2000))
    assert exactly.cut is False
    assert len(exactly.description) == 2000


def test_skills_and_a_skills_tags_are_cut_to_fifty() -> None:
    kept = details(stub_card("stub", skill_count=60, tag_count=70))
    assert len(kept.skills) == 50
    assert [skill.id for skill in kept.skills[:3]] == ["echo", "report", "skill-2"]
    assert {len(skill.tags) for skill in kept.skills} == {50}
    assert kept.skills[0].tags[:2] == ("tag-0", "tag-1")
    assert kept.cut is True
    assert details(stub_card("stub", skill_count=50, tag_count=50)).cut is False
    assert details(stub_card("stub", skill_count=51)).cut is True
    assert details(stub_card("stub", tag_count=51)).cut is True


def test_every_known_address_is_removed_from_every_text() -> None:
    scrubber = AddressScrubber()
    scrubber.mark_saved(URL)
    scrubber.mark_saved("http://localhost:9996")
    card = stub_card("stub", description=f"Reach me at {URL}/a2a or my friend at localhost:9996.")
    card.name = "Agent on 127.0.0.1:9998"
    card.version = "1.0 (localhost:9998)"
    card.skills[0].id = "at-127.0.0.1:9998"
    card.skills[0].name = "Echo at [::1]:9998"
    card.skills[0].description = f"Posts to {URL}"
    card.skills[0].tags.append("127.0.0.1:9996")
    kept = details(card, scrubber)
    whole = repr(kept.to_dict())
    assert "9998" not in whole
    assert "9996" not in whole
    assert kept.description == f"Reach me at {ADDRESS}/a2a or my friend at {ADDRESS}."
    assert kept.skills[0].tags == ("test", ADDRESS)
    # An address elsewhere is the agent's own claim and stays, as a card's other text does.
    assert (
        ELSEWHERE
        in details(stub_card("stub", description=f"See {ELSEWHERE}"), scrubber).description
    )


def test_an_address_is_removed_before_the_cut_could_split_it() -> None:
    scrubber = AddressScrubber()
    scrubber.mark_saved(URL)
    description = "x" * 1990 + " " + URL + " and more"
    kept = details(stub_card("stub", description=description), scrubber)
    assert len(kept.description) == 2000
    assert "127.0.0.1" not in kept.description
    assert kept.cut is True


def test_a_character_that_cannot_be_stored_is_dropped() -> None:
    card = stub_card("stub", description="before\x00after")
    card.skills[0].tags.append("a\x00tag")
    kept = details(card)
    assert kept.description == "beforeafter"
    assert kept.skills[0].tags == ("test", "atag")
    assert "\x00" not in repr(kept.to_dict())


def test_a_very_long_text_is_cut_without_being_cleaned_whole() -> None:
    scrubber = AddressScrubber()
    for number in range(220):
        scrubber.register(f"http://127.0.0.1:{8000 + number}")
    scrubbed: list[int] = []

    def scrub(text: str) -> str:
        scrubbed.append(len(text))
        return scrubber.scrub(text)

    description = ("see 127.0.0.1:8101 " * 60_000)[:900_000]
    began = time.monotonic()
    kept = card_details(stub_card("stub", description=description), scrub)
    assert time.monotonic() - began < 2
    # Since feature 006: the kept length and room for the longest token, encoded (FR-021).
    # Since convergence (T110): a longer head when cleaning shortened the first too much,
    # here twice as long, as each address is longer than what stands in for it.
    assert max(scrubbed) <= 2 * (2000 + 3 * 4096)
    assert len(kept.description) == 2000
    assert "8101" not in kept.description
    assert kept.cut is True


def test_the_stored_form_reads_back_the_same() -> None:
    kept = details(stub_card("stub", skill_count=60, text_length=2100))
    stored = kept.to_dict()
    assert stored["cut"] is True
    assert set(stored) == {"name", "description", "version", "skills", "cut"}
    assert set(stored["skills"][0]) == {"id", "name", "description", "tags"}
    assert AgentCardSummary.from_dict(stored) == kept


# Feature 005, Phase 5: details are cleaned again of an address that became known later.


def test_details_are_cleaned_again_of_an_address_that_became_known_later() -> None:
    scrubber = AddressScrubber()
    scrubber.mark_saved("http://127.0.0.1:9998")
    card = stub_card(
        "stub",
        description="I am at http://127.0.0.1:9998; my neighbour is at http://localhost:9997.",
    )
    kept = card_details(card, scrubber.scrub)
    # Cleaned of what was known when the card was read, and of nothing else.
    assert kept.description == f"I am at {ADDRESS}; my neighbour is at http://localhost:9997."
    assert cleaned(kept, scrubber.scrub) is kept

    scrubber.mark_saved("http://127.0.0.1:9997")
    again = cleaned(kept, scrubber.scrub)
    assert again.description == f"I am at {ADDRESS}; my neighbour is at {ADDRESS}."
    # Everything else is as it was kept.
    assert (again.name, again.version, again.skills, again.cut) == (
        kept.name,
        kept.version,
        kept.skills,
        kept.cut,
    )
    assert cleaned(again, scrubber.scrub) is again


def test_cleaning_again_reaches_every_text_and_keeps_each_within_the_limit() -> None:
    scrubber = AddressScrubber()
    # Shorter than what stands in for it, so that removing it makes a text longer.
    short = "[::1]:80"
    assert len(short) < len(ADDRESS)
    filler = "x" * (2000 - len(short) - 1) + " "
    kept = AgentCardSummary(
        name=f"name {short}",
        description=filler + short,
        version=f"version {short}",
        skills=(
            SkillSummary(
                f"id {short}", f"skill {short}", f"does {short}", (f"tag {short}", "plain")
            ),
        ),
    )
    assert len(kept.description) == 2000
    scrubber.mark_saved("http://[::1]:80")
    again = cleaned(kept, scrubber.scrub)
    assert again.name == f"name {ADDRESS}"
    assert again.version == f"version {ADDRESS}"
    (skill,) = again.skills
    assert (skill.id, skill.name, skill.description, skill.tags) == (
        f"id {ADDRESS}",
        f"skill {ADDRESS}",
        f"does {ADDRESS}",
        (f"tag {ADDRESS}", "plain"),
    )
    # Cut again to the limit the list's answer is held to, and marked as cut.
    assert len(again.description) == 2000
    assert again.description == (filler + ADDRESS)[:2000]
    assert again.cut is True
    assert short not in again.to_dict().__repr__()


# Feature 006, request 3 (T048): the fixed reason a failure has (research R10). Each chain is
# built the way a2a-sdk 1.3.0 and httpx 0.28.1 raise it: the SDK's own handling of an HTTP
# error, and httpx's own mapping of what its connection pool raised.


def refused_by_status(status: int) -> A2AClientError:
    """What the SDK's client raises for a JSON-RPC request answered with ``status``."""
    request = httpx.Request("POST", f"{URL}/a2a")
    response = httpx.Response(status, request=request, text="refused, at http://10.9.8.7:443")
    try:
        with handle_http_exceptions():
            response.raise_for_status()
    except A2AClientError as error:
        return error
    raise AssertionError("the SDK raised nothing")


class _RaisingPool:
    """A connection pool that fails the way httpcore's does while connecting."""

    def __init__(self, fail: Callable[[], None]) -> None:
        self.fail = fail

    async def handle_async_request(self, request: object) -> object:
        del request
        self.fail()
        raise AssertionError("the pool raised nothing")

    async def __aenter__(self) -> "_RaisingPool":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def aclose(self) -> None:
        return None


def mapped_by_httpx(fail: Callable[[], None]) -> httpx.AsyncHTTPTransport:
    """httpx's own transport over a pool that raises ``fail``'s error, so the error reaches
    the client through httpx's mapping. ``_pool`` is the attribute ``CheckedTransport`` sets
    too (research R3, pinned by T005)."""
    transport = httpx.AsyncHTTPTransport()
    transport._pool = cast(Any, _RaisingPool(fail))  # pyright: ignore[reportPrivateUsage] - httpx's pool, as R3 pins it
    return transport


def certificate_refused() -> None:
    # httpcore turns the TLS error into its own within the ``except`` block, so the
    # verification error is its context.
    try:
        raise ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get issuer")
    except ssl.SSLError as exc:
        raise httpcore.ConnectError(str(exc)) from exc


def name_not_resolved() -> None:
    # As httpcore's own backend raises it: the resolver's error is the context only.
    resolver = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    error = httpcore.ConnectError(str(resolver))
    error.__context__ = resolver
    raise error


def forbidden() -> None:
    raise ForbiddenDestination


async def failure_of(transport: httpx.AsyncBaseTransport) -> BaseException:
    async with client_of(transport) as http:
        try:
            await http.get(f"{URL}/a2a")
        except httpx.HTTPError as error:
            return error
    raise AssertionError("the request did not fail")


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_call_is_credential_refused_when_the_token_went_with_it(status: int) -> None:
    error = refused_by_status(status)
    assert isinstance(error.__cause__, httpx.HTTPStatusError)
    assert failure_code(error, presented=True) == "credential_refused"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_call_is_undeclared_when_the_card_asked_for_nothing(status: int) -> None:
    assert failure_code(refused_by_status(status), presented=False) == "undeclared_credential"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_card_request_is_card_needs_credential(status: int) -> None:
    error = refused_by_status(status)
    assert failure_code(error, card=True) == "card_needs_credential"
    # Whatever was presented: the card's request never carries the token.
    assert failure_code(error, card=True, presented=True) == "card_needs_credential"


@pytest.mark.parametrize("status", [400, 404, 500, 502])
def test_another_status_has_no_fixed_reason(status: int) -> None:
    assert failure_code(refused_by_status(status), presented=True) is None


@pytest.mark.parametrize(
    ("fail", "code"),
    [
        (certificate_refused, "certificate"),
        (forbidden, "host_forbidden"),
        (name_not_resolved, "name_unresolved"),
    ],
    ids=["certificate", "forbidden", "unresolved"],
)
async def test_a_connection_failure_is_found_in_its_chain(
    fail: Callable[[], None], code: str
) -> None:
    error = await failure_of(mapped_by_httpx(fail))
    assert isinstance(error, httpx.ConnectError)
    assert failure_code(error) == code
    assert failure_code(error, card=True) == code
    # Behind the SDK's own error too, as a call meets it.
    try:
        with handle_http_exceptions():
            raise error
    except A2AClientError as wrapped:
        assert failure_code(wrapped, presented=True) == code


async def test_any_other_failure_has_no_fixed_reason() -> None:
    def refused_connection() -> None:
        raise httpcore.ConnectError("[Errno 111] Connection refused")

    assert failure_code(await failure_of(mapped_by_httpx(refused_connection))) is None
    assert failure_code(RuntimeError("something else")) is None
    assert failure_code(httpx.ReadTimeout("timed out")) is None


def test_a_chain_that_loops_ends() -> None:
    first, second = RuntimeError("one"), RuntimeError("two")
    first.__context__, second.__context__ = second, first
    assert failure_code(first) is None


@pytest.mark.parametrize(
    ("fail", "code"),
    [
        (certificate_refused, "certificate"),
        (forbidden, "host_forbidden"),
        (name_not_resolved, "name_unresolved"),
    ],
    ids=["certificate", "forbidden", "unresolved"],
)
async def test_a_card_read_says_why_its_connection_failed(
    fail: Callable[[], None], code: CardCode
) -> None:
    async with client_of(mapped_by_httpx(fail)) as http:
        with pytest.raises(CardError) as raised:
            await read_card(http, URL, limit=5)
    assert raised.value.problem == CardProblem(code, SENTENCES[code])
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize("status", [401, 403])
async def test_a_card_that_needs_a_credential_says_so(status: int) -> None:
    problem, transport = await problem_of(make_stub("stub", card_body=b"", card_status=status))
    assert problem == CardProblem(
        "card_needs_credential", "The agent's card cannot be read without a credential."
    )
    (request,) = transport.requests
    assert "authorization" not in request.headers


def test_the_sentences_of_request_3() -> None:
    assert {code: SENTENCES[code] for code in REQUEST_3} == {
        "card_needs_credential": "The agent's card cannot be read without a credential.",
        "credential_refused": "The agent refused the credential Freyja presented.",
        "undeclared_credential": "The agent asks for a credential its card does not declare.",
        "certificate": "The agent's certificate was not accepted.",
        "host_forbidden": "The agent's host leads to an address agents may not be at.",
        "name_unresolved": "The agent's host name could not be resolved.",
    }
    assert Refusal.of("credential_refused") == Refusal(
        "credential_refused", SENTENCES["credential_refused"]
    )


REQUEST_3: tuple[ProblemCode, ...] = (
    "card_needs_credential",
    "credential_refused",
    "undeclared_credential",
    "certificate",
    "host_forbidden",
    "name_unresolved",
)
