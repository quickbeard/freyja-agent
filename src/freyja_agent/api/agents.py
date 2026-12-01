"""The routes of the Agents section (feature 005, contracts/openapi.yaml, research R16).

The agents an operator saved are operator-managed configuration: kept in the service's
database and changed only through these routes (constitution principle IV). An agent's
address is in the body of an answer of these routes and in no other answer of the service;
an environment agent's address is in none. The router refuses a request that changes
something when a page of another origin made it, by the rule the LLM routes apply.

Adding an agent, moving one, and checking one read its card and nothing more: the agent
receives no message and no task (FR-027). Changing an agent's approval choice and removing
an agent contact no agent at all. A move and a removal give up the agent's pending tasks in
the same transaction, and no cancel is sent (FR-024).
An agent requires approval unless a request says otherwise; the console asks an operator to
confirm before it sends such a request (FR-011).

The agents' approval mode (feature 010) is returned with the list and changed with
``PUT /agents/mode``: ``manual`` has every message to every agent wait for a person, and
``auto`` lets an agent whose approval choice is ``none`` run without one. It contacts no
agent.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal, TypedDict

from a2a.types import AgentCard as A2aCard
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import SecretStr

from freyja_agent.api.guards import NoInputRoute, refuse_other_origins
from freyja_agent.api.schemas import (
    AGENT_ID_PATTERN,
    Agent,
    AgentCard,
    AgentChanged,
    AgentCheck,
    AgentCreate,
    AgentList,
    AgentRemoved,
    AgentSkillClaim,
    AgentsMode,
    AgentUpdate,
)
from freyja_agent.config import NOT_PLACED, destination, is_placed
from freyja_agent.delegates.a2a_agents import AgentCardSummary, AgentLink
from freyja_agent.delegates.addresses import SCRUBBER, TOKENS, TokenScrubber, scrub_about_agents
from freyja_agent.delegates.agent_cards import CardError, CardProblem, card_details, cleaned
from freyja_agent.delegates.agent_registry import (
    ADDRESS_IS_AN_ENVIRONMENT_AGENT,
    AgentRegistry,
    AgentSet,
)
from freyja_agent.delegates.agent_tokens import (
    TokenSecretMissingError,
    TokenUnreadableError,
    callers_in_force,
    decrypt_token,
    encrypt_token,
    equals_a_callers,
    token_hint,
)
from freyja_agent.runtime.runtime import RunContext, Runtime
from freyja_agent.runtime.saved_agents import (
    AGENT_LIMIT,
    REMOVE,
    AddressTakenError,
    AgentChangedError,
    AgentLimitError,
    AgentNotFoundError,
    NameTakenError,
    SavedAgentRecord,
    StoredToken,
    TokenChange,
    same_place,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/agents",
    tags=["agents"],
    route_class=NoInputRoute,
    dependencies=[Depends(refuse_other_origins("Agents"))],
)

# The states a warning is about: the agent cannot be handed work now (FR-001a).
UNUSABLE = ("unreachable", "not_in_use")

# A card read a person asked for ends within this many seconds, whatever the service's limit
# for reading a card is set to: the console's server stops waiting after thirty (FR-014,
# research R15). A constant of the contract, not a setting.
CARD_READ_SECONDS = 20.0

# The refusals of an add, in the service's words. None holds a name or an address.
SAVED_NAME_TAKEN = "Another saved agent has this name."
SAVED_ADDRESS_TAKEN = "Another saved agent is at this address."
LIMIT_REACHED = f"{AGENT_LIMIT} agents are saved, which is the most there can be."
NOT_FOUND = "There is no agent with this id."
NOT_IN_USE = "This saved agent is not in use, so it cannot be checked."
UNREADABLE = "The saved agents could not be read."
# The refusals of a change.
CHANGED_SINCE = "The agent was changed since this page read it. Nothing was changed."
ENVIRONMENT_READ_ONLY = "An agent named in the environment cannot be changed here."
ENVIRONMENT_NOT_REMOVED = "An agent named in the environment cannot be removed here."
# Feature 006: a token equal to a caller's (FR-006), named by its rule and never its value.
A_CALLERS_CREDENTIAL = "The token is one this deployment accepts from a caller; enter another."
ONLY_REMOVED = "This saved agent is not in use, so it can only be removed."

AgentIdPath = Annotated[str, Path(min_length=1, max_length=64, pattern=AGENT_ID_PATTERN)]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _placed(registry: AgentRegistry, url: str) -> None:
    """Refuse an address that is neither on this machine nor at an agent host (006 FR-002),
    before anything is requested from it (SC-007), as the address's other rules refuse: a
    422 on ``url`` in the rule's own sentence, which repeats nothing of what was entered."""
    if not is_placed(url, registry.agent_hosts):
        raise RequestValidationError(
            [{"type": "agent_address", "loc": ("body", "url"), "msg": NOT_PLACED}]
        )


def _runtime(request: Request) -> Runtime:
    return request.app.state.runtime


def _claims(card: AgentCardSummary | None) -> AgentCard | None:
    """Card details as the list returns them; None for a card this instance has not read.

    Cleaned again of every address the process knows now: what a card said before another
    agent was saved at an address it names is kept as it was read (FR-028).
    """
    if card is None:
        return None
    card = cleaned(card, scrub_about_agents)
    return AgentCard(
        name=card.name,
        description=card.description,
        version=card.version,
        skills=[
            AgentSkillClaim(
                id=skill.id, name=skill.name, description=skill.description, tags=list(skill.tags)
            )
            for skill in card.skills
        ],
        cut=card.cut,
    )


class _Attempt(TypedDict):
    """The three fields of an agent's answer that say how the last attempt to use it went."""

    state: Literal["reachable", "unreachable", "not_tried", "not_in_use"]
    checked_at: datetime | None
    reason: str | None


def _attempt(link: AgentLink) -> _Attempt:
    """The outcome of this instance's most recent attempt to use the link's agent (FR-003)."""
    if not link.tried:
        return {"state": "not_tried", "checked_at": None, "reason": None}
    if link.reachable:
        return {"state": "reachable", "checked_at": link.checked_at, "reason": None}
    # Already stripped of every address and cut to 500 characters by ``AgentLink.mark``.
    return {"state": "unreachable", "checked_at": link.checked_at, "reason": link.error}


def _from_the_environment(link: AgentLink, pending: int) -> Agent:
    """An environment agent: nothing of it can be changed, and its address is not shown."""
    return Agent(
        id=f"env.{link.name}",
        name=link.name,
        source="environment",
        approval="none" if link.read_only else "required",
        url=None,
        version=None,
        card=_claims(link.card),
        pending_tasks=pending,
        created_at=None,
        updated_at=None,
        token_hint=token_hint(link.token),
        credential=link.credential,
        **_attempt(link),
    )


def _saved(record: SavedAgentRecord, agents: AgentSet | None, pending: int) -> Agent:
    """A saved agent as the store has it, with this instance's view of whether it answers.

    ``agents`` is the set that view is read from: a context's, or the one this instance
    took up after a change it made; None when it has none.
    """
    link = agents.link(record.name) if agents is not None else None
    unused = (
        next((found for found in agents.not_in_use if found.record.id == record.id), None)
        if agents is not None
        else None
    )
    if unused is not None:
        attempt: _Attempt = {
            "state": "not_in_use",
            "checked_at": None,
            "reason": unused.reason,
        }
    elif link is not None and link.ref == record.ref:
        attempt = _attempt(link)
    else:
        # Saved or moved since this context's set was read: nothing has tried it yet.
        attempt = {"state": "not_tried", "checked_at": None, "reason": None}
    return Agent(
        id=record.id,
        name=record.name,
        source="saved",
        approval="none" if record.read_only else "required",
        url=record.url,
        version=record.version,
        # The details an operator saw when the agent was saved, moved, or last checked.
        card=_claims(AgentCardSummary.from_dict(record.card)),
        pending_tasks=pending,
        created_at=record.created_at,
        updated_at=record.updated_at,
        # Feature 006: the stored token's last four characters, kept in clear (FR-020).
        token_hint=record.token_hint,
        credential=link.credential if link is not None and link.ref == record.ref else None,
        **attempt,
    )


async def agent_list(runtime: Runtime) -> AgentList:
    """Every agent as this instance sees it: the environment's first, then the saved by name.

    Read from the database and from what this instance holds in memory: one context, then
    the saved agents and the pending counts. No agent is contacted (FR-003).

    The list returns addresses and the versions a change is made from, so it never answers
    with an earlier list: when the saved agents cannot be read it answers with an error
    (FR-004), where the catalog and a thread's state answer from what the instance last had.
    """
    try:
        context = await runtime.begin_run()
    except Exception as exc:
        logger.warning("The agents could not be listed: %s", type(exc).__name__)
        raise _error(500, "internal", UNREADABLE) from None
    try:
        try:
            records = await runtime.saved_agents.list_agents()
            mode = await runtime.saved_agents.mode()
            counts = await runtime.agent_tasks.pending_counts()
            # A saved agent's, at every address it has had: what a move or a removal
            # gives up, which is what the confirmations show (FR-024, research R10).
            saved_counts = await runtime.saved_agents.pending_counts()
        except Exception as exc:
            logger.warning("The agents could not be listed: %s", type(exc).__name__)
            raise _error(500, "internal", UNREADABLE) from None
        listed = [
            _from_the_environment(link, counts.get((link.name, None), 0))
            for link in context.links
            if link.source == "environment"
        ]
        listed += [
            _saved(record, context.agents, saved_counts.get(record.id, 0))
            for record in sorted(records, key=lambda found: found.name)
        ]
    finally:
        await context.release()
    return AgentList(
        agents=listed,
        mode=mode,
        limit=AGENT_LIMIT,
        unusable=sum(1 for agent in listed if agent.state in UNUSABLE),
    )


@router.get("", response_model=AgentList)
async def list_agents(request: Request) -> AgentList:
    """List every agent Freyja may hand work to, with this instance's view of each."""
    return await agent_list(_runtime(request))


@router.put("/mode", response_model=AgentsMode)
async def set_agents_mode(body: AgentsMode, request: Request) -> AgentsMode:
    """Set the agents' approval mode (feature 010, FR-001, FR-004, FR-005).

    ``manual`` holds at once, on every instance, also for runs in progress: every agent tool
    reads the mode before it sends a message no person decided. ``auto`` holds from the next
    run. A request that changes nothing answers with the mode. This instance takes a change
    up at once, and every other at its next context.
    """
    runtime = _runtime(request)
    try:
        before = await runtime.saved_agents.mode()
        kept = await runtime.saved_agents.set_mode(body.mode)
    except Exception as exc:
        logger.warning("The agents' mode was not changed: %s", type(exc).__name__)
        raise _error(500, "internal", "The agents' mode could not be changed.") from None
    if kept != before:
        logger.info("Agents' approval mode changed: %s, was %s", kept, before)
        if runtime.registry is not None:
            try:
                await runtime.registry.refresh()
            except Exception as exc:
                # The change stands: this instance, like every other, takes it up at its
                # next context.
                logger.warning(
                    "The agents' mode was changed, and this instance could not take it up "
                    "at once: %s",
                    type(exc).__name__,
                )
    return AgentsMode(mode=kept)


def _taken(reason: str) -> HTTPException:
    """The refusal for a name or an address the environment has, by the rule that found it."""
    code = "address_taken" if reason == ADDRESS_IS_AN_ENVIRONMENT_AGENT else "name_taken"
    return _error(409, code, reason)


def _unusable(problem: CardProblem) -> HTTPException:
    """The refusal for an agent whose card cannot be used: the code and its sentence (FR-016)."""
    return HTTPException(
        status_code=409,
        detail={"code": "agent_unusable", "reason": problem.code, "message": problem.message},
    )


async def _card_or_problem(
    registry: AgentRegistry, name: str, url: str, limit: float, *, has_token: bool = False
) -> A2aCard | CardProblem:
    """The card at ``url``, or why it cannot be used. The problem is returned, not raised,
    so that the refusal a route makes of it is raised outside the handling of the read's
    own error and carries nothing of it. ``has_token`` says whether the agent will have a
    token there (feature 006)."""
    try:
        return await registry.read_card(name, url, limit=limit, has_token=has_token)
    except CardError as error:
        return error.problem


def _stored(runtime: Runtime, token: SecretStr) -> StoredToken:
    """A token as the store keeps it, or the refusal (feature 006, FR-006, FR-009).

    A token that is a caller's in force is refused, and one with no secret to protect it.
    Neither refusal repeats it. It joins the token scrubber once it is stored (``_scrubbed``):
    the scrubber is never emptied, so a token refused here must not grow it (convergence).
    """
    if equals_a_callers(token, callers_in_force(runtime.settings)):
        raise _error(409, "token_not_allowed", A_CALLERS_CREDENTIAL)
    refused: HTTPException | None = None
    try:
        return StoredToken(
            encrypt_token(token, runtime.settings.secret_key), token_hint(token) or ""
        )
    except TokenSecretMissingError as exc:
        refused = _error(409, "secret_not_configured", str(exc))
    raise refused


def _without(*tokens: SecretStr | None) -> Callable[[str], str]:
    """What text about an agent goes through before card details are kept: every known
    address and token, and ``tokens``, the ones a request handles, with a scrubber of its
    own. A token joins the process's scrubber only once it is stored, and an instance that
    has not made the agent's link does not hold the stored one, so a card that repeats
    either never puts it in the store or an answer (Constitution IV, FR-021; convergence)."""
    given = [token.get_secret_value() for token in tokens if token is not None]
    if not given:
        return scrub_about_agents
    own = TokenScrubber()
    own.set(given, group="agents")
    return lambda text: own.scrub(scrub_about_agents(text))


def _details(card: A2aCard, *tokens: SecretStr | None) -> AgentCardSummary:
    """A card's details as they are kept, without ``tokens`` (``_without``)."""
    return card_details(card, _without(*tokens))


def _stored_token(runtime: Runtime, record: SavedAgentRecord) -> SecretStr | None:
    """The agent's stored token, read only to clean card details of it, whatever the
    change does with it; None when it has none, or it cannot be read (convergence)."""
    if record.token_encrypted is None:
        return None
    try:
        return decrypt_token(record.token_encrypted, runtime.settings.secret_key)
    except TokenUnreadableError:
        return None


async def _clean_kept_card(runtime: Runtime, record: SavedAgentRecord, token: SecretStr) -> None:
    """Write back the agent's kept card details without ``token`` when they held it.

    The details are those the agent has now, read again, and are written under its key of
    now, only over the details read; when another write lands first and this one is refused,
    they are read and written again, so that the agent's token as it is is not kept
    (convergence, T112, T114). A
    failure leaves the change as it stands and is logged naming the agent alone.
    """
    current: SavedAgentRecord | None = record
    try:
        for _attempt in range(_CLEANING_ATTEMPTS):
            if current is None:
                return
            kept = AgentCardSummary.from_dict(current.card)
            clean = cleaned(kept, _without(token))
            if clean is kept:
                return
            # Only over the card read: a write landing between would be lost otherwise.
            written = await runtime.saved_agents.replace_card(
                current.id, current.link_key, clean.to_dict(), expected=current.card
            )
            if written.recorded:
                return
            current = await runtime.saved_agents.get_agent(record.id)
        logger.warning(
            "Agent %s: its card details were not cleaned: changed meanwhile", record.name
        )
    except Exception as exc:
        logger.warning(
            "Agent %s: its card details were not cleaned: %s", record.name, type(exc).__name__
        )


# How many times the cleaning of kept details is written when changes keep landing first.
_CLEANING_ATTEMPTS = 3


def _scrubbed(token: SecretStr | None) -> None:
    """Take a token that was just stored out of every text from now on (FR-021). The link
    made with it adds it too; this holds from the moment the store has it."""
    if token is not None:
        TOKENS.add([token.get_secret_value()], group="agents")


def _log_token(
    name: str,
    before: SavedAgentRecord | None,
    after: SavedAgentRecord,
    *,
    removed: bool = False,
) -> None:
    """The line of FR-027 for a change of a saved agent's token, naming the agent only.
    ``removed`` says the request removed it, also in a move that would have discarded it."""
    if before is not None and after.token_version == before.token_version:
        return
    if after.token_encrypted is None:
        if before is None or before.token_encrypted is None:
            return
        moved = after.address_version != before.address_version
        what = "discarded by the move" if moved and not removed else "removed"
    else:
        what = "added" if before is None or before.token_encrypted is None else "replaced"
    # Semgrep takes the word "token" in the format for a secret being logged; the arguments
    # are the agent's name and one of four fixed words, and nothing of a token.
    # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure
    logger.info("Agent %s: its token was %s", name, what)


async def _free(runtime: Runtime, registry: AgentRegistry, name: str, leads_to: str) -> None:
    """Refuse a name or an address that is taken, or an add beyond the limit (FR-006).

    What the environment has first, which the store does not know, then what is saved. All
    of it before any card is read; the store decides again when the agent is saved.
    """
    reason = registry.overridden(name, leads_to)
    if reason is not None:
        raise _taken(reason)
    try:
        records = await runtime.saved_agents.list_agents()
    except Exception as exc:
        logger.warning("Agent %s was not added: %s", name, type(exc).__name__)
        raise _error(500, "internal", UNREADABLE) from None
    if len(records) >= AGENT_LIMIT:
        raise _error(409, "agent_limit", LIMIT_REACHED)
    if any(record.name == name for record in records):
        raise _error(409, "name_taken", SAVED_NAME_TAKEN)
    if any(record.destination == leads_to for record in records):
        raise _error(409, "address_taken", SAVED_ADDRESS_TAKEN)


async def _save(
    runtime: Runtime, body: AgentCreate, card: AgentCardSummary, token: StoredToken | None
) -> SavedAgentRecord:
    """Save the agent; the store decides on the name, the address, and the limit again."""
    refused: HTTPException | None = None
    try:
        return await runtime.saved_agents.add(
            name=body.name,
            url=body.url,
            card=card.to_dict(),
            read_only=body.approval == "none",
            token=token,
        )
    except NameTakenError:
        refused = _error(409, "name_taken", SAVED_NAME_TAKEN)
    except AddressTakenError:
        refused = _error(409, "address_taken", SAVED_ADDRESS_TAKEN)
    except AgentLimitError:
        refused = _error(409, "agent_limit", LIMIT_REACHED)
    except Exception as exc:
        # What a database says may name its own address, or the value it refused.
        logger.warning("Agent %s was not added: %s", body.name, type(exc).__name__)
        refused = _error(500, "internal", "The agent could not be saved.")
    # Raised here, not in a handler, so that no error of the store is kept behind it.
    raise refused


@router.post("", response_model=Agent, status_code=201)
async def add_agent(body: AgentCreate, request: Request) -> Agent:
    """Add an agent: read its card at the address, and save it when it can be used.

    Nothing is saved for an agent that cannot be used, and the agent is sent nothing but the
    request for its card (FR-008, FR-027). The saved agent requires approval unless the
    request chose ``none``. On success this instance takes the change up at once, and every
    other at its next context.
    """
    runtime = _runtime(request)
    registry = runtime.registry
    if registry is None:
        raise _error(500, "internal", "This instance cannot add agents.")
    name, url = body.name, body.url
    _placed(registry, url)
    await _free(runtime, registry, name, destination(url))
    # Feature 006: a token is refused before anything is requested (FR-006, FR-009).
    token = _stored(runtime, body.token) if body.token is not None else None
    slots = runtime.card_reads
    busy = slots.refusal(None)
    if busy is not None:
        raise _error(409, "check_busy", busy)
    slots.take(None)
    try:
        # Known to the scrubber before it is first requested, whatever comes of the request.
        SCRUBBER.register(url)
        limit = min(runtime.settings.a2a_startup_timeout_seconds, CARD_READ_SECONDS)
        card = await _card_or_problem(registry, name, url, limit, has_token=token is not None)
        if isinstance(card, CardProblem):
            logger.info("Agent %s was not added: %s", name, card.message)
            raise _unusable(card)
        record = await _save(runtime, body, _details(card, body.token), token)
        _scrubbed(body.token)
    finally:
        slots.release(None)
    # A saved agent's address is kept by the scrubber for as long as the process runs.
    SCRUBBER.mark_saved(record.url)
    agents: AgentSet | None = None
    try:
        # With the card just read, so that it is not read a second time.
        agents = await registry.adopt(record, card, limit=limit)
    except Exception as exc:
        # The add stands: this instance, like every other, takes it up at its next context.
        logger.warning(
            "Agent %s was added, and this instance could not take it up at once: %s",
            name,
            type(exc).__name__,
        )
    logger.info(
        "Agent added: %s (%s), approval %s",
        record.name,
        record.id,
        "none" if record.read_only else "required",
    )
    _log_token(record.name, None, record)
    return _saved(record, agents, 0)


def _approval(read_only: bool) -> str:
    return "none" if read_only else "required"


def _from_the_environment_or_unknown(runtime: Runtime, agent_id: str, sentence: str) -> None:
    """Refuse an id of the environment's form: such an agent is never changed or removed."""
    if agent_id.startswith("env."):
        if agent_id.removeprefix("env.") in runtime.settings.a2a_agents:
            raise _error(409, "agent_read_only", sentence)
        raise _error(404, "agent_not_found", NOT_FOUND)


async def _changeable(
    runtime: Runtime, registry: AgentRegistry, agent_id: str
) -> tuple[SavedAgentRecord, int, list[SavedAgentRecord]]:
    """The saved agent a change is for, its pending tasks, and every saved agent; or the
    refusal (FR-009, FR-017).

    An environment agent is never changed here, and a saved agent the environment overrides
    can only be removed. Read from the store, not from a set this instance holds: what is
    refused or allowed is what is saved now.
    """
    _from_the_environment_or_unknown(runtime, agent_id, ENVIRONMENT_READ_ONLY)
    try:
        records = await runtime.saved_agents.list_agents()
        counts = await runtime.saved_agents.pending_counts()
    except Exception as exc:
        logger.warning("Agent %s was not changed: %s", agent_id, type(exc).__name__)
        raise _error(500, "internal", UNREADABLE) from None
    record = next((found for found in records if found.id == agent_id), None)
    if record is None:
        raise _error(404, "agent_not_found", NOT_FOUND)
    # Overridden by the environment, or at a host the deployment no longer lists (006 FR-004).
    if registry.why_not_in_use(record) is not None:
        raise _error(409, "agent_read_only", ONLY_REMOVED)
    return record, counts.get(record.id, 0), records


def _tasks(count: int) -> str:
    return "1 task was given up" if count == 1 else f"{count} tasks were given up"


async def _card_at(
    runtime: Runtime, registry: AgentRegistry, name: str, url: str, *, has_token: bool
) -> A2aCard:
    """Read the card at an address a saved agent is to move to, or refuse (FR-009, FR-014).

    One of the instance's four card reads, and not the agent's own slot: a move of an agent
    that is being checked goes ahead. Returns the card as it was read.
    """
    slots = runtime.card_reads
    busy = slots.refusal(None)
    if busy is not None:
        raise _error(409, "check_busy", busy)
    slots.take(None)
    try:
        # Known to the scrubber before it is first requested, whatever comes of the request.
        SCRUBBER.register(url)
        limit = min(runtime.settings.a2a_startup_timeout_seconds, CARD_READ_SECONDS)
        card = await _card_or_problem(registry, name, url, limit, has_token=has_token)
        if isinstance(card, CardProblem):
            logger.info("Agent %s was not moved: %s", name, card.message)
            raise _unusable(card)
        return card
    finally:
        slots.release(None)


@router.patch("/{agent_id}", response_model=AgentChanged)
async def change_agent(agent_id: AgentIdPath, body: AgentUpdate, request: Request) -> AgentChanged:
    """Change a saved agent's address, its approval choice, or both (FR-009, FR-012).

    A change of the approval choice alone reads no card and contacts no agent, so it is not
    refused because of the agent's state, and the agent's pending tasks stay as they are
    (FR-026). Requiring approval holds at once, also for runs in progress, because every
    tool of a saved agent reads the agent before it sends (FR-022); running without approval
    holds from the next run.

    A change of address is a move. The card at the new address is read first, and an agent
    that cannot be used there is refused with the earlier address left in place. The move
    gives up every task pending for the agent, in the same transaction. An address that is
    the saved one in another spelling is no move.

    A request that changes nothing answers with the agent. This instance takes a change up
    at once, and every other at its next context.
    """
    runtime = _runtime(request)
    registry = runtime.registry
    if registry is None:
        raise _error(500, "internal", "This instance cannot change agents.")
    if body.url is not None:
        # Before the agent is looked up, as the address's other rules are checked before
        # it: an address nowhere an agent may be is refused for what it is (006 FR-002).
        _placed(registry, body.url)
    record, pending, records = await _changeable(runtime, registry, agent_id)
    if record.version != body.version:
        # Before any card is read; the store decides again when the change is written.
        raise _error(409, "agent_changed", CHANGED_SINCE)
    url = body.url if body.url is not None and body.url != record.url else None
    # Feature 006 (FR-008, FR-011): left out keeps the token, a string replaces it, and null
    # removes it. A token is refused before anything is requested.
    token: TokenChange = None
    if body.token is not None:
        token = _stored(runtime, body.token)
    elif body.token_sent:
        token = REMOVE
    card: A2aCard | None = None
    details: AgentCardSummary | None = None
    if url is not None:
        leads_to = destination(url)
        if registry.overridden(record.name, leads_to) is not None:
            raise _error(409, "address_taken", ADDRESS_IS_AN_ENVIRONMENT_AGENT)
        if any(found.destination == leads_to and found.id != record.id for found in records):
            raise _error(409, "address_taken", SAVED_ADDRESS_TAKEN)
        # Whether the agent will have a token at the new address: one given, or the stored
        # one, which a move to another scheme, host, or port discards (FR-011). A card that
        # asks for one where none would be is refused, and nothing changes.
        if body.token_sent:
            has_token = body.token is not None
        else:
            has_token = record.token_encrypted is not None and same_place(record.url, url)
        card = await _card_at(runtime, registry, record.name, url, has_token=has_token)
        # Of the token given, and of the stored one, whether the move keeps, discards,
        # removes, or replaces it (convergence, T104, T108).
        details = _details(card, body.token, _stored_token(runtime, record))
    refused: HTTPException | None = None
    changed, given_up = record, 0
    try:
        changed, given_up = await runtime.saved_agents.change(
            agent_id,
            body.version,
            read_only=None if body.approval is None else body.approval == "none",
            url=url,
            card=details.to_dict() if details is not None else None,
            token=token,
        )
    except AgentNotFoundError:
        refused = _error(404, "agent_not_found", NOT_FOUND)
    except AgentChangedError:
        refused = _error(409, "agent_changed", CHANGED_SINCE)
    except AddressTakenError:
        refused = _error(409, "address_taken", SAVED_ADDRESS_TAKEN)
    except Exception as exc:
        # What a database says may name its own address, or the value it refused.
        logger.warning("Agent %s was not changed: %s", record.name, type(exc).__name__)
        refused = _error(500, "internal", "The agent could not be changed.")
    if refused is not None:
        # Raised here, not in a handler, so that no error of the store is kept behind it.
        raise refused
    _scrubbed(body.token)
    moved = changed.address_version != record.address_version
    if body.token is not None and not moved:
        # A token entered without a move: the details kept from an earlier reading are
        # cleaned of it too, so no instance lists it (convergence, T107).
        await _clean_kept_card(runtime, changed, body.token)
    if moved:
        # A saved agent's address is kept by the scrubber for as long as the process runs.
        SCRUBBER.mark_saved(changed.url)
    agents: AgentSet | None = None
    try:
        if moved and card is not None:
            # A new link with a new client, connected with the card that was just read. It
            # waits no longer for another reading of that link than a card read may take.
            limit = min(runtime.settings.a2a_startup_timeout_seconds, CARD_READ_SECONDS)
            agents = await registry.adopt(changed, card, limit=limit)
        else:
            agents = await registry.refresh()
    except Exception as exc:
        # The change stands: this instance, like every other, takes it up at its next context.
        logger.warning(
            "Agent %s was changed, and this instance could not take it up at once: %s",
            changed.name,
            type(exc).__name__,
        )
    if changed.version != record.version:
        what = []
        if moved:
            what.append("its address changed")
        if changed.read_only != record.read_only:
            what.append(
                f"its approval choice is now {_approval(changed.read_only)}, "
                f"was {_approval(record.read_only)}"
            )
        logger.info(
            "Agent changed: %s (%s): %s%s",
            changed.name,
            changed.id,
            ", and ".join(what) or "its token changed",
            f"; {_tasks(given_up)}" if moved else "",
        )
        _log_token(changed.name, record, changed, removed=token == REMOVE)
    # A move gave up every task that was pending; any other change gives up none (FR-026).
    return AgentChanged(agent=_saved(changed, agents, 0 if moved else pending), given_up=given_up)


@router.delete("/{agent_id}", response_model=AgentRemoved)
async def remove_agent(
    agent_id: AgentIdPath,
    version: Annotated[int, Query(ge=1)],
    request: Request,
) -> AgentRemoved:
    """Remove a saved agent, giving up its pending tasks in the same transaction (FR-010).

    It holds at once: every tool of a saved agent reads the agent before it sends, so a run
    in progress sends it nothing more (FR-022), and the next run has neither of its tools.
    No agent is contacted and no cancel is sent. A saved agent that is not in use can be
    removed; an agent named in the environment cannot.
    """
    runtime = _runtime(request)
    registry = runtime.registry
    if registry is None:
        raise _error(500, "internal", "This instance cannot remove agents.")
    _from_the_environment_or_unknown(runtime, agent_id, ENVIRONMENT_NOT_REMOVED)
    try:
        record = await runtime.saved_agents.get_agent(agent_id)
    except Exception as exc:
        logger.warning("Agent %s was not removed: %s", agent_id, type(exc).__name__)
        raise _error(500, "internal", UNREADABLE) from None
    if record is None:
        raise _error(404, "agent_not_found", NOT_FOUND)
    refused: HTTPException | None = None
    given_up = 0
    try:
        given_up = await runtime.saved_agents.remove(agent_id, version)
    except AgentNotFoundError:
        refused = _error(404, "agent_not_found", NOT_FOUND)
    except AgentChangedError:
        refused = _error(409, "agent_changed", CHANGED_SINCE)
    except Exception as exc:
        logger.warning("Agent %s was not removed: %s", record.name, type(exc).__name__)
        refused = _error(500, "internal", "The agent could not be removed.")
    if refused is not None:
        raise refused
    try:
        await registry.refresh()
    except Exception as exc:
        # The removal stands: no run sends the agent anything, whatever this instance holds.
        logger.warning(
            "Agent %s was removed, and this instance could not take it up at once: %s",
            record.name,
            type(exc).__name__,
        )
    logger.info("Agent removed: %s (%s); %s", record.name, record.id, _tasks(given_up))
    return AgentRemoved(given_up=given_up)


@dataclass(frozen=True)
class _InUse:
    """An agent in use as a check needs it: its link, and its record when it is a saved one."""

    link: AgentLink
    record: SavedAgentRecord | None


def _in_use(context: RunContext, agent_id: str) -> _InUse:
    """The agent ``agent_id`` names in this context's set, or the refusal (FR-013).

    ``env.<name>`` names an environment agent, and anything else a saved agent's id. Only an
    agent in use can be checked: a saved agent the environment overrides has no link.
    """
    agents = context.agents
    if agents is None:
        raise _error(404, "agent_not_found", NOT_FOUND)
    if agent_id.startswith("env."):
        link = agents.link(agent_id.removeprefix("env."))
        if link is None or link.source != "environment":
            raise _error(404, "agent_not_found", NOT_FOUND)
        return _InUse(link, None)
    if any(unused.record.id == agent_id for unused in agents.not_in_use):
        raise _error(409, "agent_read_only", NOT_IN_USE)
    record = next((found for found in agents.records.values() if found.id == agent_id), None)
    link = agents.link(record.name) if record is not None else None
    if record is None or link is None:
        raise _error(404, "agent_not_found", NOT_FOUND)
    return _InUse(link, record)


def _differs(before: AgentCardSummary | None, read: AgentCardSummary | None) -> bool:
    """Whether the details a check read are other than those kept or shown before it.

    Both as they read now: details are cleaned of the addresses known when they were read,
    so the ones from before are cleaned again first. An address that became an agent's
    since is then gone from both, and its going is not a change of the card (FR-013).
    Details read where none were kept or shown replace none.
    """
    if before is None or read is None:
        return False
    return cleaned(before, scrub_about_agents) != read


async def _still_there(runtime: Runtime, record: SavedAgentRecord) -> bool:
    """Whether the saved agent is still the one that was checked: not moved, not removed,
    its token not changed, and its kept card details not replaced by another write
    (feature 006, convergence T117, T120)."""
    now = await runtime.saved_agents.get_agent(record.id)
    return now is not None and now.link_key == record.link_key and now.card == record.card


@router.post("/{agent_id}/check", response_model=AgentCheck)
async def check_agent(agent_id: AgentIdPath, request: Request) -> AgentCheck:
    """Read an agent's card again and say whether the agent can be used (FR-013).

    For a saved agent and for an environment agent, and for nothing but an agent in use. The
    card is read through the agent's link, so a read that succeeds connects the link and one
    that fails leaves it not connected: hand-offs then fail with the reason until a later
    read succeeds. A saved agent's kept details are replaced when the card can be used and
    differs, which every instance takes up at its next context; an environment agent's are
    this instance's own. Nothing else changes: no address, no approval choice, no thread,
    and no task.
    """
    runtime = _runtime(request)
    try:
        context = await runtime.begin_run()
    except Exception as exc:
        logger.warning("Agent %s was not checked: %s", agent_id, type(exc).__name__)
        raise _error(500, "internal", UNREADABLE) from None
    slots = runtime.card_reads
    taken = False
    try:
        # The context is held for as long as the link is used: its set keeps the link open.
        agent = _in_use(context, agent_id)
        link, record = agent.link, agent.record
        busy = slots.refusal(agent_id)
        if busy is not None:
            raise _error(409, "check_busy", busy)
        slots.take(agent_id)
        taken = True
        limit = min(runtime.settings.a2a_startup_timeout_seconds, CARD_READ_SECONDS)
        shown = link.card
        problem: CardProblem | None = None
        try:
            await link.connect(limit=limit)
        except CardError as error:
            problem = error.problem
        checked_at = link.checked_at if link.tried else datetime.now(UTC)
        if problem is not None:
            # The warning of startup, since a card read for the agent failed (FR-030).
            logger.warning("Agent %s cannot be used: %s", link.name, problem.message)
        recorded, card_changed = True, False
        if record is None:
            # An environment agent's details are the ones this instance last read; the link
            # took them, and had the tools built again when they differ. The first details
            # an agent ever showed replace none.
            card_changed = problem is None and _differs(shown, link.card)
        else:
            failure: HTTPException | None = None
            try:
                kept_details = AgentCardSummary.from_dict(record.card)
                read = link.last_read
                if problem is None and read is not None and _differs(kept_details, read):
                    # Kept only while the agent has the address and the token of the link
                    # that read it: a change of either since then keeps nothing of it
                    # (convergence, T109).
                    kept = await runtime.saved_agents.replace_card(
                        record.id,
                        link.link_key or record.link_key,
                        read.to_dict(),
                        expected=record.card,
                    )
                    recorded, card_changed = kept.recorded, kept.changed
                else:
                    recorded = await _still_there(runtime, record)
            except Exception as exc:
                logger.warning("Agent %s was checked: %s", link.name, type(exc).__name__)
                failure = _error(500, "internal", "The check's result could not be recorded.")
            if failure is not None:
                raise failure
    finally:
        if taken:
            slots.release(agent_id)
        await context.release()
    logger.info(
        "Agent checked: %s (%s): %s; %s",
        link.name,
        agent_id,
        # The sentence without its full stop: another clause follows it in this line.
        (
            "it can be used"
            if problem is None
            else f"it cannot be used: {problem.message.rstrip('.')}"
        ),
        (
            f"its card details were {'replaced' if card_changed else 'not replaced'}"
            if recorded
            else "the agent was moved or removed, or its token or its card details changed, "
            "meanwhile, so nothing was recorded"
        ),
    )
    return AgentCheck(
        usable=problem is None,
        reason=problem.code if problem is not None else None,
        message=problem.message if problem is not None else None,
        checked_at=checked_at,
        recorded=recorded,
        card_changed=card_changed,
    )
