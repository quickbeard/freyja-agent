"""What a card asks of the one who calls its agent (feature 006, FR-012; research R5; T027).

A card's requirements, and each skill's, are read as OpenAPI reads them: a list of
alternatives, any one of which meets the requirement, each naming the schemes it needs
together. The card asks for no credential when every requirement can be met with nothing, for
a bearer token when every one can be met with nothing or with a bearer token and one cannot
with nothing, and for another kind of credential otherwise.
"""

from typing import Any

import pytest
from a2a.client.card_resolver import parse_agent_card
from a2a.types import (
    AgentCard,
    AgentSkill,
    APIKeySecurityScheme,
    HTTPAuthSecurityScheme,
    MutualTlsSecurityScheme,
    OAuth2SecurityScheme,
    OpenIdConnectSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
    StringList,
)
from pydantic import SecretStr

from freyja_agent.delegates.agent_cards import card_code, card_credential
from tests.nowhere import KEY

SCHEMES: dict[str, SecurityScheme] = {
    "bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="bearer")),
    "Bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="Bearer")),
    "basic": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="basic")),
    "key": SecurityScheme(
        api_key_security_scheme=APIKeySecurityScheme(location="header", name="X-Key")
    ),
    "oauth": SecurityScheme(oauth2_security_scheme=OAuth2SecurityScheme()),
    "oidc": SecurityScheme(
        open_id_connect_security_scheme=OpenIdConnectSecurityScheme(
            open_id_connect_url="https://id.example/.well-known/openid-configuration"
        )
    ),
    "mtls": SecurityScheme(mtls_security_scheme=MutualTlsSecurityScheme()),
}


def alternative(*names: str) -> SecurityRequirement:
    """One alternative: the schemes it names, all needed together."""
    return SecurityRequirement(schemes={name: StringList(list=[]) for name in names})


def card(
    *alternatives: tuple[str, ...],
    declared: tuple[str, ...] = (),
    skill: list[tuple[str, ...]] | None = None,
) -> AgentCard:
    """A card that declares ``declared`` and every scheme it requires, whose own requirement
    is ``alternatives``, and whose one skill's is ``skill``."""
    made = AgentCard(name="stub")
    named = {name for names in (*alternatives, *(skill or [])) for name in names} | set(declared)
    for name in named & set(SCHEMES):
        made.security_schemes[name].CopyFrom(SCHEMES[name])
    made.security_requirements.extend(alternative(*names) for names in alternatives)
    if skill is not None:
        made.skills.append(AgentSkill(id="s", name="s", description="s"))
        made.skills[0].security_requirements.extend(alternative(*names) for names in skill)
    return made


@pytest.mark.parametrize(
    ("made", "asks"),
    [
        pytest.param(card(), "none", id="no-requirement"),
        pytest.param(card(declared=("bearer",)), "none", id="declared-not-required"),
        pytest.param(card(()), "none", id="an-alternative-that-names-nothing"),
        pytest.param(card(("bearer",)), "bearer", id="bearer-required"),
        pytest.param(card(("Bearer",)), "bearer", id="bearer-in-another-case"),
        pytest.param(card(("bearer",), ()), "none", id="bearer-or-nothing"),
        pytest.param(card(skill=[("bearer",)]), "bearer", id="a-skill-requires-bearer"),
        pytest.param(card(("bearer",), ("key",)), "bearer", id="bearer-or-an-api-key"),
        pytest.param(card(("key",)), "other", id="an-api-key"),
        pytest.param(card(("oauth",)), "other", id="oauth"),
        pytest.param(card(("oidc",)), "other", id="openid-connect"),
        pytest.param(card(("mtls",)), "other", id="mutual-tls"),
        pytest.param(card(("basic",)), "other", id="http-basic"),
        pytest.param(card(("undeclared",)), "other", id="a-scheme-not-declared"),
        pytest.param(card(("bearer", "key")), "other", id="bearer-and-an-api-key-together"),
        pytest.param(card(("bearer",), skill=[("key",)]), "other", id="a-skill-requires-a-key"),
    ],
)
def test_what_a_card_asks_for(made: AgentCard, asks: str) -> None:
    assert card_credential(made) == asks


@pytest.mark.parametrize(
    ("made", "has_token", "code"),
    [
        (card(), False, None),
        (card(declared=("bearer", "key")), False, None),
        (card(("bearer",)), False, "credential_missing"),
        (card(("bearer",)), True, None),
        (card(("key",)), True, "auth_required"),
    ],
)
def test_whether_a_card_can_be_used_follows_what_it_asks_for(
    made: AgentCard, has_token: bool, code: str | None
) -> None:
    made.supported_interfaces.add(url="http://127.0.0.1:9999", protocol_binding="JSONRPC")
    made.default_input_modes.append("text/plain")
    assert card_code(made, has_token=has_token) == code


def _v03(security: list[dict[str, list[str]]], skill: list[dict[str, list[str]]]) -> AgentCard:
    data: dict[str, Any] = {
        "name": "stub",
        "description": "A stand-in.",
        "url": "http://127.0.0.1:9999",
        "version": "1.0.0",
        "protocolVersion": "0.3.0",
        "capabilities": {},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "securitySchemes": {
            "bearer": {"type": "http", "scheme": "bearer"},
            "key": {"type": "apiKey", "in": "header", "name": "X-Key"},
        },
        "security": security,
        "skills": [
            {"id": "s", "name": "s", "description": "s", "tags": [], "security": skill},
        ],
    }
    return parse_agent_card(data)


@pytest.mark.parametrize(
    ("security", "skill", "asks"),
    [
        ([], [], "none"),
        ([{"bearer": []}], [], "bearer"),
        ([{"bearer": []}, {}], [], "none"),
        ([], [{"bearer": []}], "bearer"),
        ([{"key": []}], [], "other"),
        ([{"bearer": []}], [{"key": []}], "other"),
    ],
)
def test_a_card_of_the_earlier_protocol_gives_the_same_answers(
    security: list[dict[str, list[str]]], skill: list[dict[str, list[str]]], asks: str
) -> None:
    assert card_credential(_v03(security, skill)) == asks


# Review of request 2: a long token across the cut of card details, a token as an id, and
# what the link says a card asked for after a reading that failed.


def test_a_long_token_across_the_cut_of_a_card_s_text_leaves_no_part_of_itself() -> None:
    from freyja_agent.delegates.addresses import AGENT_WITHHELD, TOKENS, scrub_about_agents
    from freyja_agent.delegates.agent_cards import card_details

    long_token = "q" * 4096
    TOKENS.add([long_token], group="agents")
    made = card()
    made.description = "d" * 1500 + long_token
    details = card_details(made, scrub_about_agents)
    assert "q" not in details.description
    assert details.description.startswith("d" * 1500 + AGENT_WITHHELD[:10])


def test_a_task_id_that_holds_a_token_makes_the_reply_malformed() -> None:
    from a2a.types import Task

    from freyja_agent.delegates.a2a_agents import SendOutcome, malformed
    from freyja_agent.delegates.addresses import TOKENS

    TOKENS.add(["sk-recognizable-other-0002"], group="agents")
    outcome = SendOutcome(task=Task(id="sk-recognizable-other-0002", context_id="c-1"))
    assert malformed(outcome) == "its task id holds a token"


async def test_what_a_card_asked_for_is_known_also_after_a_reading_that_failed() -> None:
    import httpx

    from freyja_agent.config import A2aAgentConfig
    from freyja_agent.delegates.a2a_agents import AgentLink
    from freyja_agent.delegates.agent_cards import CardError

    def usable(made: AgentCard) -> AgentCard:
        made.supported_interfaces.add(url="http://127.0.0.1:9999", protocol_binding="JSONRPC")
        made.default_input_modes.append("text/plain")
        made.capabilities.streaming = True
        return made

    link = AgentLink(
        "stub",
        A2aAgentConfig(url="http://127.0.0.1:9999", token=SecretStr(KEY)),
        transport=lambda _name, _url: httpx.MockTransport(lambda _request: httpx.Response(500)),
        call_timeout=1,
    )
    await link.connect(usable(card(("bearer",))), limit=1)
    assert (link.connected, link.credential) == (True, "bearer")
    with pytest.raises(CardError):
        await link.connect(usable(card(("key",))), limit=1)
    assert (link.connected, link.credential) == (False, "other")
    await link.close()


async def test_what_a_card_asks_for_is_known_when_it_asks_for_a_token_none_is_configured_for() -> (
    None
):
    """The walk of the quickstart (request 5, section 2 step 3): an agent with no token whose
    card asks for one is unusable with `credential_missing`, and `credential` says `bearer`,
    what the card asked for at the reading (FR-022)."""
    from freyja_agent.config import A2aAgentConfig
    from freyja_agent.delegates.a2a_agents import AgentLink
    from freyja_agent.delegates.agent_cards import CardError
    from tests.a2a_stub import make_stub
    from tests.asgi_stream import StreamingASGITransport

    stub = make_stub("stub", token=KEY)
    link = AgentLink(
        "stub",
        A2aAgentConfig(url="http://127.0.0.1:9999"),
        transport=lambda _name, _url: StreamingASGITransport(stub.app),
        call_timeout=1,
    )
    try:
        with pytest.raises(CardError) as raised:
            await link.connect(limit=1)
    finally:
        await link.close()
    assert raised.value.code == "credential_missing"
    assert (link.connected, link.credential) == (False, "bearer")
    # Only the card was requested, without a header.
    assert stub.record.headers == [("/.well-known/agent-card.json", False)]


async def test_a_stored_token_that_cannot_be_presented_is_the_reason_whatever_the_card_asks() -> (
    None
):
    """Convergence (T096): a saved agent whose stored token cannot be read is listed with
    `credential_unreadable`, also when its card asks for another kind of credential, so the
    console offers to enter the token again (FR-009, research R8)."""
    import httpx

    from freyja_agent.config import A2aAgentConfig
    from freyja_agent.delegates.a2a_agents import AgentLink
    from freyja_agent.delegates.agent_cards import CardError, CardProblem

    other = card(("key",))
    other.supported_interfaces.add(url="http://127.0.0.1:9999", protocol_binding="JSONRPC")
    other.default_input_modes.append("text/plain")
    link = AgentLink(
        "stub",
        A2aAgentConfig(url="http://127.0.0.1:9999"),
        transport=lambda _name, _url: httpx.MockTransport(lambda _request: httpx.Response(500)),
        call_timeout=1,
        withheld=CardProblem.of("credential_unreadable"),
    )
    try:
        with pytest.raises(CardError) as raised:
            await link.connect(other, limit=1)
    finally:
        await link.close()
    assert raised.value.code == "credential_unreadable"
    assert link.credential == "other"


@pytest.mark.parametrize("length", [93, 256, 1024, 4096])
def test_a_card_that_repeats_a_long_token_keeps_no_part_of_it_after_the_cut(length: int) -> None:
    """Convergence (T110): each token cleaned away shortens the text, which pulls what the
    first cut left of a token into the kept part; that remnant is dropped (FR-021)."""
    from freyja_agent.delegates.addresses import TokenScrubber
    from freyja_agent.delegates.agent_cards import card_details

    long_token = ("k" + "0123456789abcdef" * 300)[:length]
    own = TokenScrubber()
    own.set([long_token], group="agents")
    made = card()
    made.description = long_token * (20000 // length + 4)
    details = card_details(made, own.scrub)
    for start in range(0, length - 16, 16):
        assert long_token[start : start + 16] not in details.description
