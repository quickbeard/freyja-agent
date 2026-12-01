"""Reading an agent's card, and what is kept of it (feature 005, research R5).

One function, ``read_card``, makes the one request that reads a card: at startup, for an add,
a move, and a check, and when a link connects later. It reads at most one megabyte, follows
no redirect, and either returns the card or raises a ``CardError`` whose ``CardProblem`` is
one of its codes, each with a sentence the service words itself (FR-007, FR-016). Nothing an
agent or a library said is in such a sentence, and neither is the address.

Feature 006 adds the reasons a remote agent brings (research R10): ``failure_code`` finds in
a failure's chain a credential refused, a certificate not accepted, a host that leads where
agents may not be, or a name that does not resolve. A refusal of a call is a ``Refusal``,
since a card read never finds one.

``card_details`` gives what is kept, shown, and used to describe an agent's tools: the card's
texts, cut and with every known address removed (FR-002, FR-028). ``cleaned`` removes from
kept details an address that became known after they were read.
"""

import asyncio
import json
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from a2a.client.card_resolver import parse_agent_card
from a2a.types import AgentCard
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH

from freyja_agent.delegates.agent_transport import ForbiddenDestination

JSONRPC = "JSONRPC"

# A card document larger than this cannot be used (FR-007).
CARD_BYTES_LIMIT = 1024 * 1024
# What is kept of a card: each text to this many characters, and this many skills and tags of
# a skill (FR-002).
TEXT_LIMIT = 2000
SKILL_LIMIT = 50
TAG_LIMIT = 50
# How much of a text is cleaned of addresses before it is cut: the kept length, and room for
# the longest address that could start inside it.
# Feature 006: room for a whole token, of up to 4,096 characters and in its longest encoded
# form, past the kept length, so no part of one is cut away from what removes it (FR-021).
_MARGIN = 3 * 4096
_CLEANED = TEXT_LIMIT + _MARGIN

CardCode = Literal[
    "no_answer",
    "timeout",
    "no_card",
    "unreadable",
    "redirect",
    "too_large",
    "auth_required",
    "credential_missing",
    "no_text",
    "no_interface",
    # Feature 006 (FR-016, research R10).
    "card_needs_credential",
    "certificate",
    "host_forbidden",
    "name_unresolved",
    # Request 4: a saved agent's stored token cannot be presented.
    "credential_unreadable",
    "credential_is_callers",
]
# What a call to an agent can meet and a card read cannot: a request answered 401 or 403
# (feature 006, FR-017).
RefusalCode = Literal["credential_refused", "undeclared_credential"]
ProblemCode = CardCode | RefusalCode

# One fixed sentence per way of failing (data-model.md "Card problem"). ``timeout`` takes the
# number of seconds.
SENTENCES: dict[ProblemCode, str] = {
    "no_answer": "Nothing answered at the address.",
    "timeout": "The agent did not answer within {seconds} seconds.",
    "no_card": "Something answered at the address, but it served no agent card.",
    "unreadable": "The agent's card could not be read.",
    "redirect": "The address answered with a redirect, which is not followed.",
    "too_large": "The agent's card is larger than one megabyte.",
    # Since feature 006 (FR-016): a card that asks for a kind of credential Freyja does not
    # have, and one that asks for a bearer token while the agent has none.
    "auth_required": "The agent asks for a kind of credential Freyja does not have.",
    "credential_missing": "The agent asks for a bearer token, and none is configured for it.",
    "no_text": "The agent's card does not accept text messages.",
    "no_interface": "The agent's card offers no JSON-RPC interface.",
    # Feature 006 (FR-016): each worded wholly by the service, holding no token, address,
    # host, or text of an agent or a library.
    "card_needs_credential": "The agent's card cannot be read without a credential.",
    "certificate": "The agent's certificate was not accepted.",
    "host_forbidden": "The agent's host leads to an address agents may not be at.",
    "name_unresolved": "The agent's host name could not be resolved.",
    "credential_refused": "The agent refused the credential Freyja presented.",
    "undeclared_credential": "The agent asks for a credential its card does not declare.",
    "credential_unreadable": (
        "The agent's stored token cannot be read with the current FREYJA_SECRET_KEY; enter "
        "it again or remove the agent."
    ),
    "credential_is_callers": (
        "The agent's stored token is one this deployment accepts from a caller; enter another."
    ),
}


@dataclass(frozen=True)
class CardProblem:
    """Why an agent cannot be used: a code, and the service's own sentence for it."""

    code: CardCode
    message: str

    @classmethod
    def of(cls, code: CardCode, *, seconds: float | None = None) -> "CardProblem":
        shown = f"{seconds:g}" if seconds is not None else ""
        return cls(code, SENTENCES[code].format(seconds=shown))


@dataclass(frozen=True)
class Refusal:
    """A request the agent answered 401 or 403 (feature 006, FR-017): a code, and the
    service's own sentence for it."""

    code: RefusalCode
    message: str

    @classmethod
    def of(cls, code: RefusalCode) -> "Refusal":
        return cls(code, SENTENCES[code])


# The statuses that refuse a request for its credential.
_REFUSING = frozenset({401, 403})


def _chain(exc: BaseException) -> list[BaseException]:
    """``exc`` and every exception behind it, by cause and by context, each once.

    httpx keeps a resolver's and a TLS handshake's error as the context of its own, not as
    its cause (request 1, note 7), so both links are followed.
    """
    seen: list[BaseException] = []
    waiting: list[BaseException] = [exc]
    while waiting:
        current = waiting.pop(0)
        if any(current is known for known in seen):
            continue
        seen.append(current)
        waiting += [
            behind for behind in (current.__cause__, current.__context__) if behind is not None
        ]
    return seen


def failure_code(
    exc: BaseException, *, card: bool = False, presented: bool = False
) -> ProblemCode | None:
    """The fixed reason a failure to reach an agent has, or None (feature 006, research R10).

    ``card`` says the failure is the card's own request's; ``presented`` that the request
    carried the agent's token. A 401 or 403 is ``card_needs_credential`` on the card's
    request, ``credential_refused`` on a call the token went with, and
    ``undeclared_credential`` on one it did not, since the card asked for none. A failure
    that is none of these is None, and keeps the handling feature 005 gives it.
    """
    for found in _chain(exc):
        if isinstance(found, httpx.HTTPStatusError):
            if found.response.status_code in _REFUSING:
                if card:
                    return "card_needs_credential"
                return "credential_refused" if presented else "undeclared_credential"
        elif isinstance(found, ssl.SSLCertVerificationError):
            return "certificate"
        elif isinstance(found, ForbiddenDestination):
            return "host_forbidden"
        elif isinstance(found, socket.gaierror):
            return "name_unresolved"
    return None


def call_problem(exc: BaseException, *, presented: bool) -> "CardProblem | Refusal | None":
    """What a call's failure is, as the problem a link records, or None (research R10)."""
    code = failure_code(exc, presented=presented)
    if code in ("credential_refused", "undeclared_credential"):
        return Refusal.of(code)
    return CardProblem.of(code) if code is not None else None


class CardError(Exception):
    """Raised by ``read_card``. ``problem`` says which of the nine it was."""

    def __init__(self, code: CardCode, *, seconds: float | None = None) -> None:
        self.problem = CardProblem.of(code, seconds=seconds)
        super().__init__(self.problem.message)

    @classmethod
    def of(cls, problem: CardProblem) -> "CardError":
        """The error for a problem already found, for a caller that waited for its reading."""
        error = cls.__new__(cls)
        error.problem = problem
        Exception.__init__(error, problem.message)
        return error

    @property
    def code(self) -> CardCode:
        return self.problem.code

    @property
    def message(self) -> str:
        return self.problem.message


@dataclass(frozen=True)
class SkillSummary:
    id: str
    name: str
    description: str
    tags: tuple[str, ...]


@dataclass(frozen=True)
class AgentCardSummary:
    """What the catalog and the tool description show from a card: the agent's own claims."""

    name: str
    description: str
    version: str
    skills: tuple[SkillSummary, ...]
    # True when a text, the skills, or a skill's tags were cut to the limits of FR-002.
    cut: bool = False

    @classmethod
    def from_card(cls, card: AgentCard) -> "AgentCardSummary":
        return cls(
            name=card.name,
            description=card.description,
            version=card.version,
            skills=tuple(
                SkillSummary(skill.id, skill.name, skill.description, tuple(skill.tags))
                for skill in card.skills
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        """The form the card details are stored and returned in."""
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "skills": [
                {
                    "id": skill.id,
                    "name": skill.name,
                    "description": skill.description,
                    "tags": list(skill.tags),
                }
                for skill in self.skills
            ],
            "cut": self.cut,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentCardSummary":
        return cls(
            name=data["name"],
            description=data["description"],
            version=data["version"],
            skills=tuple(
                SkillSummary(skill["id"], skill["name"], skill["description"], tuple(skill["tags"]))
                for skill in data["skills"]
            ),
            cut=bool(data.get("cut", False)),
        )


# What a card asks of the one who calls its agent (feature 006, FR-012, research R5).
Credential = Literal["none", "bearer", "other"]


def _met_by(alternative: Any, card: AgentCard) -> Credential:
    """What one alternative of a requirement is met with: nothing, a bearer token, or
    something else. An alternative names schemes, all of which are needed together."""
    names = list(alternative.schemes)
    if not names:
        return "none"
    if len(names) > 1 or names[0] not in card.security_schemes:
        return "other"
    scheme = card.security_schemes[names[0]]
    if scheme.WhichOneof("scheme") != "http_auth_security_scheme":
        return "other"
    return "bearer" if scheme.http_auth_security_scheme.scheme.lower() == "bearer" else "other"


def card_credential(card: AgentCard) -> Credential:
    """What a card asks for (FR-012): ``none`` when every requirement it states, for the
    agent and for each of its skills, can be met with nothing; ``bearer`` when every one can
    be met with nothing or with a bearer token, and one cannot with nothing; ``other`` in
    every other case. A scheme the card describes and no requirement names counts for
    nothing."""
    # The card's list, and each skill's, is one requirement: its entries are alternatives,
    # any one of which meets it, and an entry names the schemes it needs together.
    requirements = [list(card.security_requirements)]
    requirements += [list(skill.security_requirements) for skill in card.skills]
    asks: Credential = "none"
    for alternatives in requirements:
        if not alternatives:
            continue
        met = {_met_by(alternative, card) for alternative in alternatives}
        if "none" in met:
            continue
        if "bearer" not in met:
            return "other"
        asks = "bearer"
    return asks


def card_code(card: AgentCard, *, has_token: bool = False) -> CardCode | None:
    """Which of the checks a card fails, or None (FR-007, 003 research R3; 006 FR-012).

    ``has_token`` says whether a token is configured for the agent: a card that asks for a
    bearer token can be used only then.
    """
    credential = card_credential(card)
    if credential == "other":
        return "auth_required"
    if credential == "bearer" and not has_token:
        return "credential_missing"
    modes = list(card.default_input_modes)
    if modes and not any(mode.startswith("text/") for mode in modes):
        return "no_text"
    if not any(interface.protocol_binding == JSONRPC for interface in card.supported_interfaces):
        return "no_interface"
    return None


# The same three checks as feature 003 words them in a startup error.
_STARTUP_WORDS: dict[CardCode, str] = {
    "auth_required": "it asks for a kind of credential Freyja does not have",
    "credential_missing": "it asks for a bearer token, and none is configured for it",
    "no_text": "its card does not accept text messages",
    "no_interface": "its card offers no JSON-RPC interface",
}


def card_problem(card: AgentCard) -> str | None:
    """Why a card cannot be used, or None (003 FR-003, research R3)."""
    code = card_code(card)
    return _STARTUP_WORDS[code] if code is not None else None


async def read_card(
    http: httpx.AsyncClient, address: str, *, limit: float, has_token: bool = False
) -> AgentCard:
    """Read and check the card at ``address`` within ``limit`` seconds.

    One ``GET`` of the well-known path under the address, with ``http``, the client of the
    link the card is read for. The body is asked for unencoded and read as it arrives, so the
    size limit counts what the agent sent and nothing is decoded on the way: a body that is
    compressed all the same is not read. No redirect is followed.

    Raises ``CardError``. Whatever else the read meets is ``unreadable``, and no error of a
    library is chained to it: such an error repeats the address.
    """
    url = address.rstrip("/") + AGENT_CARD_WELL_KNOWN_PATH
    # Each failure is turned into its code here and raised after the ``except`` block, so
    # that the library's error, which holds the address, is not kept as its context either.
    code: CardCode | None = None
    body = b""
    try:
        async with asyncio.timeout(limit):
            found = await _card_body(http, url)
        if isinstance(found, bytes):
            body = found
        else:
            code = found.code
    except (TimeoutError, httpx.TimeoutException):
        code = "timeout"
    except httpx.ConnectError as exc:
        # Feature 006: a certificate, a forbidden destination, or a name that does not
        # resolve has a reason of its own (research R10).
        code = _card_failure(exc) or "no_answer"
    except Exception:
        code = "unreadable"
    if code is not None:
        raise CardError(code, seconds=limit if code == "timeout" else None)
    card = _parsed(body)
    if card is None:
        raise CardError("unreadable")
    code = card_code(card, has_token=has_token)
    if code is not None:
        raise CardError(code)
    return card


def _card_failure(exc: BaseException) -> CardCode | None:
    """The reason a card's connection failed with, among those a card read can find."""
    code = failure_code(exc, card=True)
    return None if code in ("credential_refused", "undeclared_credential") else code


def _parsed(body: bytes) -> AgentCard | None:
    try:
        return parse_agent_card(json.loads(body))
    except Exception:
        return None


# The answers that send a client elsewhere. Any other answer that is not 200 is no card.
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


async def _card_body(http: httpx.AsyncClient, url: str) -> bytes | CardProblem:
    """The body of the card document, or which problem the answer already shows."""
    request = http.build_request("GET", url, headers={"Accept-Encoding": "identity"})
    response = await http.send(request, stream=True, follow_redirects=False)
    try:
        if response.status_code in _REDIRECTS:
            return CardProblem.of("redirect")
        if response.status_code in _REFUSING:
            # Feature 006: the card itself asks for a credential (FR-016).
            return CardProblem.of("card_needs_credential")
        if response.status_code != 200:
            return CardProblem.of("no_card")
        if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
            return CardProblem.of("unreadable")
        announced = response.headers.get("content-length", "")
        if announced.isdigit() and int(announced) > CARD_BYTES_LIMIT:
            return CardProblem.of("too_large")
        body = bytearray()
        async for chunk in response.aiter_raw():
            body += chunk
            if len(body) > CARD_BYTES_LIMIT:
                return CardProblem.of("too_large")
        return bytes(body)
    finally:
        await response.aclose()


def _cleaned_head(value: str, scrub: Callable[[str], str]) -> tuple[str, bool]:
    """The start of ``value``, cleaned, long enough to keep ``TEXT_LIMIT`` characters of,
    and holding no part of an address or a token a cut split.

    Only a head of the text is cleaned, so a long text costs little. What the cut split
    stands at the end of the cleaned head, within its last ``_MARGIN`` characters, and is
    dropped. Each address or token cleaned away before it shortens the text, so when too
    little is left, a longer head is cleaned, up to the whole text, which has no cut
    (FR-021; convergence, T110). Says too whether the text was cut.
    """
    size = _CLEANED
    while True:
        if len(value) <= size:
            return scrub(value), False
        clean = scrub(value[:size])
        if len(clean) - _MARGIN >= TEXT_LIMIT:
            return clean[: len(clean) - _MARGIN], True
        size *= 2


def card_details(card: AgentCard, scrub: Callable[[str], str]) -> AgentCardSummary:
    """The details of ``card`` as they are kept and shown: cleaned of addresses, then cut.

    ``scrub`` removes every agent address the process knows, so a card that names another
    agent's address is cleaned too (FR-028). Cleaning comes first: an address the cut would
    split in two would no longer be found.
    """
    cut = False

    def text(value: str) -> str:
        nonlocal cut
        # A text is the agent's, of any length up to the card's megabyte: only the part that
        # can reach the kept text is cleaned. A NUL cannot be stored, and is dropped.
        value, was_cut = _cleaned_head(value.replace("\x00", ""), scrub)
        cut = cut or was_cut
        if len(value) > TEXT_LIMIT:
            cut = True
            return value[:TEXT_LIMIT]
        return value

    def tags(values: list[str]) -> tuple[str, ...]:
        nonlocal cut
        if len(values) > TAG_LIMIT:
            cut = True
        return tuple(text(value) for value in values[:TAG_LIMIT])

    skills = list(card.skills)
    if len(skills) > SKILL_LIMIT:
        cut = True
    summary = AgentCardSummary(
        name=text(card.name),
        description=text(card.description),
        version=text(card.version),
        skills=tuple(
            SkillSummary(
                text(skill.id), text(skill.name), text(skill.description), tags(list(skill.tags))
            )
            for skill in skills[:SKILL_LIMIT]
        ),
    )
    return AgentCardSummary(
        summary.name, summary.description, summary.version, summary.skills, cut=cut
    )


def cleaned(details: AgentCardSummary, scrub: Callable[[str], str]) -> AgentCardSummary:
    """``details`` without any address ``scrub`` knows now, each text still within its limit.

    Details are cleaned when a card is read, of the addresses known then. An address that
    becomes an agent's later may stand in what another agent's card said, kept in the
    database or read at startup. So details are cleaned again where they are used: when an
    instance makes the set its tools are described from, and in what the Agents routes
    return (FR-028).

    What stands in for an address can be longer than the address was, so a text is cut again
    when it grew past the limit. Returns ``details`` itself when nothing in it changed.
    """
    cut = details.cut
    changed = False

    def text(value: str) -> str:
        nonlocal cut, changed
        clean = scrub(value)
        if clean == value:
            return value
        changed = True
        if len(clean) > TEXT_LIMIT:
            cut = True
            return clean[:TEXT_LIMIT]
        return clean

    again = AgentCardSummary(
        name=text(details.name),
        description=text(details.description),
        version=text(details.version),
        skills=tuple(
            SkillSummary(
                text(skill.id),
                text(skill.name),
                text(skill.description),
                tuple(text(tag) for tag in skill.tags),
            )
            for skill in details.skills
        ),
        cut=cut,
    )
    return again if changed else details
