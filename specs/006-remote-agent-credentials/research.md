# Research: Delegate Agents on Other Machines, with a Credential

**Feature**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

These are the decisions the plan rests on, each with its reason and what was set aside.

- Facts marked *verified* were checked on 2026-11-30 against the code on `main` (at `9c83b4e`) and against the packages in `uv.lock`: a2a-sdk 1.3.0, httpx 0.28.1, httpcore 1.0.9, anyio 4.15.1, certifi 2026.10.23, cryptography 50.0.2. None of these checks used a network or contacted an agent.
- Facts marked *run* were seen in a short script against the installed packages.
- What could not be checked, and what is knowingly not covered, is listed at the end.

The spec was read against features 005 and 007 to 011 before this plan was made (its Clarifications, 2026-11-30). Requirement numbers are the spec's unless another feature is named.

## R1. The list of agent hosts

**Decision**: a new setting, `FREYJA_A2A_AGENT_HOSTS`, a JSON list of strings.

- **Form of an entry**: `host:port`.
  - The host is a name or an IP address. An IPv6 address is written in brackets.
  - The port is 1 to 65535 and always written.
- **Normalizing**: an entry is stripped, lowercased, and loses one trailing dot. An IP address is kept in its compressed form.
- **Names**: a name must match `HOST_NAME` (`config.py:30`, *verified*). A name in another alphabet is therefore written in its ASCII form (`xn--…`), the form it is sent in (FR-002).
- **Refused entries**:
  - `localhost`, a loopback, unspecified, or link-local address (an IPv4-mapped IPv6 address is judged by its IPv4 part);
  - an entry without a port, or with a scheme, a path, or a wildcard;
  - two entries that are the same once normalized;
  - more than 50 entries.

  Any of these stops startup with an error that names the setting and not the entry (`hide_input_in_errors`, as `FREYJA_ALLOWED_HOSTS` does).
- **Where it is kept**: `Settings.a2a_agent_hosts`, a `frozenset[tuple[str, int]]`.

**Rationale**:
- **The name.** `FREYJA_ALLOWED_HOSTS` exists and means the opposite: it lists the host names the service answers to, without ports (`config.py:358`, validator `:552-564`, *verified*). The `FREYJA_A2A_*` prefix is where every outbound agent setting lives, and `FREYJA_A2A_SERVER_*` is where the inbound ones live. So `FREYJA_A2A_AGENT_HOSTS` reads as "hosts for agents", next to `FREYJA_A2A_AGENTS`.
- **The checks.** The normalization and the "names the setting, not the entry" style are taken from the validator of `FREYJA_ALLOWED_HOSTS`.

**Alternatives considered**:
- An object keyed by host with a list of ports. Rejected: one string per place is what the clarification asked for ("each entry is one host and one port"), and what a deployer types.
- A comma-separated value. Rejected: the other list settings are JSON.

## R2. Accepting an address, and telling two apart

**Decision**: `canonical_address(url, agent_hosts)` (`config.py:120`) keeps every rule it has, apart from one. Today any host that is not local is refused (`:155`, *verified*). Now an address is accepted when its host is local, or when its `(host, port)` is an entry of the list. The port an address leaves out is the scheme's usual one.

Comparison follows FR-002:
- the host lowercased, with one trailing dot removed;
- an IP address compared by its value;
- nothing looked up.

`destination(url)` (`:179`) keeps its form for a local address: `<port><path>` (*verified*), so no stored row changes. A remote address gets `//<host>:<port><path>`. It starts with `//`, while a local destination starts with a digit, so the two can never be equal (FR-005). The UNIQUE constraint on `freyja_agents.destination` holds both.

An environment agent's address is checked in `Settings`, after every field is read: `A2aAgentConfig` alone cannot see the list. An address that is not accepted stops startup, naming the agent and the rule (FR-004). `_local_address` keeps its scheme check and loses its locality check.

A saved agent whose address is no longer accepted at a start becomes one more reason to be not in use (FR-004). It is added through `AgentRegistry._why_not_in_use` (`agent_registry.py:240-242`, *verified*), so its pending tasks are given up by the worker as at a removal (`delegation_worker.py:159-172`, *verified*).

**Rationale**: one function decides for both kinds of agent, as FR-002 asks, and it is the function the saved-agent routes and the registry already call.

**Alternatives considered**: a `host` column. Rejected: the destination already exists to say where an address leads, and a prefix keeps the 005 rows as they are.

## R3. Where a connection leads (FR-005a)

**Decision**: a new module, `delegates/agent_transport.py`, holds the transport for remote agents. `default_transport` (`a2a_agents.py:76`, *verified*) uses it for every agent at a remote address.

- **The transport**: `CheckedTransport` is a subclass of `httpx.AsyncHTTPTransport` that replaces its connection pool with `httpcore.AsyncConnectionPool(ssl_context=..., network_backend=CheckedBackend(httpcore.AnyIOBackend()))`.
- **What `CheckedBackend.connect_tcp(host, port, ...)` does**:
  1. resolves the host with `anyio.getaddrinfo`, which does not block the event loop;
  2. judges every address it gets: an IPv4-mapped, 6to4, or Teredo IPv6 address by its IPv4 part, and `0.0.0.0/8` as unspecified;
  3. refuses with `ForbiddenDestination`, a subclass of `httpcore.ConnectError`, when any of those addresses is loopback, unspecified, or link-local;
  4. otherwise connects with the inner backend to those addresses in the order they were resolved, to the next one when one does not answer.

  A connection is checked when it is opened. One the pool keeps open and uses again leads where it was checked (FR-005a). Resolving, connecting, and setting up TLS happen inside the request that opens the connection, so they count within its time limit: the card read's or the call's (`asyncio.timeout`, *verified* for both in `agent_cards.py` and `a2a_agents.py`).

  `connect_unix_socket` is refused.
- **Where it applies**: every connection, since httpcore calls `connect_tcp` for each new connection (`httpcore/_async/connection.py:113-124`, *verified*). TLS still uses the address's host name for SNI and for checking the certificate (`:149-156`, *verified*; *run*: a wrapper that dialled 127.0.0.1 for `https://localhost` passed verification with SNI `localhost`).
- **Local agents**: their addresses keep the plain transport, since FR-005a does not apply to them. Their TLS context is changed (R4).

**Rationale**:
- httpcore's network backend is the one public hook at the moment of connecting. `AsyncConnectionPool(network_backend=...)`, `AsyncNetworkBackend`, and `AnyIOBackend` are public.
- `httpx.AsyncHTTPTransport` does not take a backend, so the subclass sets its `_pool` attribute. That attribute is httpx's own, not Deep Agents', so the private-import rule does not apply.
- A test pins it: it fails if the pool of an `CheckedTransport` is not the checked one, which shows an httpx upgrade that renames the attribute.
- **Any address forbidden refuses the whole connection.** A name that leads to a loopback address among others is exactly the trick FR-005a guards against. When none is forbidden, every address is one the deployment vouches for, so falling back to the next one when the first does not answer gives up nothing (checklist F2).

**Alternatives considered**:
- A hand-written `AsyncBaseTransport`. Rejected: it would copy httpx's private mapping of exceptions and its response streams.
- Resolving once when the agent is added. Rejected by FR-005a ("for every connection and not once").
- Trying the allowed addresses in order and skipping the forbidden ones. Set aside for the reason above.

## R4. Which certificates are trusted (FR-018)

**Decision**: every agent's transport, local or remote, gets `ssl.create_default_context()` as its TLS context:
- it requires a certificate and checks the host name;
- it loads the machine's default trust paths, which honor `SSL_CERT_FILE` and `SSL_CERT_DIR`.

No setting turns verification off, and none adds an authority.

**Rationale**:
- httpx 0.28 with `verify=True` trusts certifi's bundle and not the machine's store (`httpx/_config.py:33-40`, *verified*), so an authority installed on the machine is not honored today.
- The standard library's context honors it and adds no dependency.
- The service's image carries `ca-certificates-bundle` (`/etc/ssl/certs/ca-certificates.crt`), from which the default context loads 118 authorities (*run*, on an image built from `main`).

**Alternatives considered**: `truststore`. Rejected: it is installed only as another package's dependency, and the standard library already does what FR-018 asks on Linux.

## R5. What a card asks for (FR-012, FR-015)

**Decision**: `card_credential(card)` in `delegates/agent_cards.py` returns `none`, `bearer`, or `other`, from the card's requirements and every skill's.

A card and each skill have `security_requirements`, a repeated `SecurityRequirement{schemes: map<string, StringList>}`, and the card has `security_schemes` (*verified* in a2a-sdk 1.3.0, which also maps a v0.3 card's `security` onto them). Each requirement is a set of alternatives, judged as follows:
- An alternative with no scheme is met with nothing.
- An alternative with exactly one scheme is met with a bearer token when that scheme is declared in `security_schemes` as `http_auth_security_scheme` with `scheme.lower() == "bearer"`.
- Anything else is another kind of credential: a scheme that is not declared, an API key, OAuth, OpenID Connect, mutual TLS, or two schemes together.

The card's answer is then:
- **none**: every requirement can be met with nothing, or the card states none;
- **bearer**: every requirement can be met with nothing or with a bearer token, and at least one cannot be met with nothing;
- **other**: anything else.

A scheme that is declared and not required counts for nothing.

`card_code` (`agent_cards.py:165`, *verified*) stops refusing every card with `security_requirements or security_schemes`:
- `other` is refused with the code `auth_required`, which keeps its name and gets a new sentence;
- `bearer` without a token is refused with `credential_missing`.

The answer is kept on the link with the card, so it is read anew at each connect, as FR-015 asks. The service asks for no other card: it never calls the SDK's extended card (*verified*: no call of `get_extended_agent_card`).

**Rationale**: this is FR-012 in code. The SDK's own `AuthInterceptor` stops at the first scheme it finds and would send a bearer token for OAuth too (*verified*), which FR-012 refuses.

**Alternatives considered**: a new code in place of `auth_required`. Rejected: the code already means "a kind of credential Freyja does not have", which is what FR-016 asks to keep. Changing it would change the console and the contract for nothing.

## R6. Sending the token (FR-013, FR-014)

**Decision**: a `BearerToken` interceptor (a2a-sdk `ClientCallInterceptor`, *verified* public in `a2a.client`). It is given to `ClientFactory.create` in `AgentLink._card_and_client` (`a2a_agents.py:247-249`) only when the card just read asks for a bearer token and the link has one. Its `before()` sets `Authorization: Bearer <token>` in the call context's `service_parameters`, which the transport turns into headers (`transports/http_helpers.py:43`, *verified*).

The interceptor runs for every call the SDK makes:
- `message/send` and `message/stream`, which carry a hand-off, a follow-up, or an answer;
- `tasks/get`, from the hand-off's polling, the worker, and `_already_ended`;
- `tasks/cancel`.

The card's GET does not go through the SDK (`agent_cards.py:242`, `http.send`), so it never carries the token (FR-013).

FR-014 holds three ways:
- `pinned_card` already points every interface at the configured scheme, host, and port (`a2a_agents.py:96`, *verified*);
- redirects are not followed (`follow_redirects=False`, *verified*);
- a request hook on the link's client refuses, with an error that holds neither the URL nor the token, any request that carries an `Authorization` header to another scheme, host, or port. That hook is the backstop, and a test drives it with a card that points elsewhere.

**Rationale**: a header on the client would also go with the card's GET. An interceptor is the SDK's own per-call hook and sees every call.

**Alternatives considered**:
- `httpx.Auth` on the client, turned off for the card request. Rejected: the card request would rely on remembering to turn it off, which is the one thing FR-013 forbids getting wrong.
- The SDK's `AuthInterceptor`: R5.

## R7. A token that belongs to its place, and a run that keeps its own

**Decision**: a saved agent gains three columns: `token_encrypted`, `token_hint`, and `token_version`, an integer with default 0 (data-model). `token_version` moves on every change of the token: entered, replaced, removed, or discarded by a move (FR-011).

A link is reused across sets of agents while its `link_key` is unchanged (`agent_registry.py:265-279`, *verified*, today `ref`). The key becomes `<id>:<address_version>:<token_version>`. The agent ref that tasks carry stays `<id>:<address_version>`.

A token change therefore:
- builds a new link for the runs that start afterwards;
- leaves a run in progress the link, and the token, it was built with, since a run holds its set (`runtime.py:377-409`, *verified*);
- gives up no task, because the tasks' ref did not change (FR-010).

**FR-011** is applied in the store, in the same transaction as the change. When a change of address changes the scheme, the host, or the port, the stored token is cleared and `token_version` moves, unless the same request gives a token. A change of the path alone keeps it. Moving to another place and back cannot recover a cleared token, since the clearing is stored.

**A change that changes only the token** is a change in the sense of 005 FR-012: it moves `version` and the revision. Today a change with nothing to change returns without moving them (`saved_agents.py:310`, `:491`, *verified*). A token change is a change, so it moves them.

**Rationale**: the two facts change at different times. A task belongs to an address (005 FR-025), and a token belongs to the runs that start after it was set (FR-010). A single ref would either give up tasks at a token change, or let a run in progress see a new token.

**Alternatives considered**: reading the token at each request. Rejected: a run in progress would change tokens part way, against FR-010, and every request would decrypt.

## R8. Storing a token (FR-008, FR-009)

**Decision**: a token is encrypted with Fernet under `FREYJA_SECRET_KEY`, using the helpers feature 004 uses (`llm/secrets.py`, `encrypt` and `decrypt`, *verified*). A new module, `delegates/agent_tokens.py`, holds what is the agents' own:
- the token's rule, imported from `config.py`, where `CALLER_TOKEN` (`config.py:219`, *verified*: `[!-~]{16,4096}`, which is FR-006 exactly) is renamed `TOKEN` and kept under its old name as an alias;
- the hint, the last four characters;
- two errors with their own sentences, which name the token and not an API key:
  - `TokenSecretMissing` refuses a save with 409 `secret_not_configured`, the code the profile routes give (`api/llm.py:203-210`, *verified*);
  - `TokenUnreadable` marks the agent unreachable with the reason `credential_unreadable`.

The registry decrypts a saved agent's token when it makes a link. A token that cannot be read gives a link with no token and that reason: the agent is not used, and the service starts (FR-009).

**Rationale**: principle IV asks for the same protection a model key has. Reusing the helpers keeps one place that knows Fernet, and the module of its own keeps the agents' words out of `llm/`.

**Alternatives considered**: a second secret for agents. Rejected by FR-008: it is the same secret.

## R9. A token that equals a caller's (FR-006)

**Decision**: the comparison is made with the callers in force (`Settings.a2a_server_callers`, empty while feature 009 is off, *verified* `config.py:472-481`):
- an environment agent's token is compared in `Settings`, after every field is read, and an equal one stops startup naming the agent and the rule;
- a saved agent's token is compared in the route, and an equal one is refused with 409 `token_not_allowed`;
- a stored token that has become one is found by the registry when it makes the link, and gives the reason `credential_is_callers`.

The comparison is exact and runs in constant time per caller (`hmac.compare_digest`).

**Rationale**: the spec's answer of 2026-11-30. A caller that is not in force is not accepted by the service, so a token equal to its token hands nobody anything.

**Alternatives considered**: comparing with the callers in the environment while the feature is off. Rejected: those values are not read and not checked when the feature is off.

## R10. Recognizing a refusal (FR-016, FR-017)

**Decision**: one classifier, `failure_code(exc)` in `delegates/agent_cards.py`, walks an exception's cause chain and returns a fixed code. Each code has a fixed sentence:

| What is found in the cause chain | Code |
|---|---|
| an `httpx.HTTPStatusError` with 401 or 403, on a call the token went with | `credential_refused` |
| the same, on a call to an agent whose card asks for no credential | `undeclared_credential` |
| the same, on the card's GET | `card_needs_credential` |
| `ssl.SSLCertVerificationError` | `certificate` |
| `ForbiddenDestination` (R3) | `host_forbidden` |
| `socket.gaierror` | `name_unresolved` |

All of these were *run* against a2a-sdk 1.3.0 and httpx 0.28.1:
- a 401 or 403 on a message, a get, or a cancel arrives as `A2AClientError` whose cause is `httpx.HTTPStatusError`, from which the status can be read (`a2a/client/transports/http_helpers.py:36`);
- a certificate that is refused arrives as `httpx.ConnectError` ← `httpcore.ConnectError` ← `SSLCertVerificationError`;
- a name that does not resolve arrives the same way, with `socket.gaierror` at the end of the chain.

The classifier is used where an agent's failure is met:
- the card's read (`agent_cards.py:212-249`), where today a connect error is `no_answer` and any status other than 200 is `no_card`;
- `send_message` (`a2a_agents.py:640`);
- `_poll` (`:604`);
- `_cancel` (`a2a_tools.py:877-915`), where today a 401 reads as "could not be reached";
- the worker's `_check` (`delegation_worker.py:278-322`).

**When an agent refuses**, the link records the code, its sentence, and the time, and its state becomes unreachable. A hand-off, an answer, or a cancel that met the refusal becomes an error result naming the agent, as an error result does today: the tool raises and the run goes on (`handle_tool_error=True`, `a2a_tools.py:207,214`, *verified*). Nothing is sent again.

**The link also keeps `refused: bool`**:
- The worker's `_check_all` (`delegation_worker.py:180`) reads no task of a refused link.
- The hand-off's own polling stops at a refusal, and its task stays pending.
- The flag is cleared when a message a run sent is accepted.
- A token change builds a new link (R7), and a start builds new links, so those two cases clear it as well.
- When an agent asks for a bearer token and none can be presented, the link is not connected and only its card is read. `_check_all` already reads nothing for a link that is not connected (*verified*).

**Rationale**: the codes are the service's own words, so a reason holds no text from an agent or a library (FR-016). The flag lives on the link, which is the one thing every path that reaches an agent already holds.

**Reading of SC-012 across instances**: the flag is per instance, since the worker is per instance and tasks move between instances when a claim lapses (`agent_tasks.py:727`, *verified*). An instance that has not met the refusal presents the token once and then stops, as an instance just started does. Storing the flag would need a row for environment agents, which have none. The spec says a restart lets the service try again, and an instance that never met the refusal is in that position. SC-012 is read as holding per instance (plan, Corrections).

**Alternatives considered**: a column on `freyja_agents_state`. Rejected for the reason above.

## R11. A token never appears (FR-020, FR-021)

**Decision**: `TokenScrubber` (`delegates/addresses.py:299-341`, *verified*) gets groups. `set(group, tokens)` replaces one group, and the scrubber's texts are the union of every group's. Callers use the group `callers`, with the replacement text kept as `[caller token]`. Agents use the group `agents`, with `[agent token]`.

The agents' group is filled by the registry:
- every environment agent's token at start;
- each saved agent's token when it is decrypted for a link.

A token, once added, stays until the process ends, like a saved address (`mark_saved`, *verified*): a run in progress may still hold a replaced one. `install_log_scrubber`'s check for an empty scrubber covers both groups.

What is cleaned of tokens, and where:

| Text | Today (*verified*) | After |
|---|---|---|
| a log record of any logger, at any level | callers' tokens | both groups |
| `AgentLink.describe` (reasons, error results) | addresses only, then cut to 500 | tokens and addresses, then cut |
| `progress_text`, `kept_progress`, the progress put on the stream | nothing; cut to 2,000 | tokens first, then the cut (FR-021) |
| a reply and an outcome (`a2a_result_text`, `_record`, `outcome_text`) | nothing | tokens |
| card details (`card_details`, `cleaned`) | addresses | tokens and addresses |
| a console run's events (`UnattendedRuns._scrubbed`) | addresses | tokens and addresses |
| a run's error kept in the list of threads | addresses, before the cut | tokens and addresses, before the cut |
| what a caller is given (`ReceivedTasks.clean`) | callers' tokens, addresses, keys | both groups |

An agent's replies and progress are cleaned of tokens and not of addresses. 005 FR-028 still leaves an agent's own words unsearched for an address.

Telemetry exports no free text (`runtime/telemetry.py:90-122`; errors go out by class name only, *verified*). Its proof is extended (R16), and its code does not change.

**Rationale**: one scrubber for every token keeps one place to search. Groups keep callers and agents from erasing each other: today `Callers.forget()` sets an empty list, which would remove agents' tokens too (*verified*).

## R12. A remote host by itself (FR-023)

**Decision**: the address scrubber gains the set of remote agents' hosts, registered with their addresses, and a second method, `scrub_hosts(text)`. It removes whole addresses as `scrub` does, and also a known remote host where it stands as a whole name. A whole name means the same boundaries `_HOST_AND_PORT` uses (*verified*): no letter, digit, dot, or hyphen on either side, apart from a dot that ends a sentence. `scrub` is unchanged.

Where each is used:

- **`scrub_hosts`, on text the service words, or a library's**:
  - the library's or agent's part of an error, before it is put into the service's sentence (`describe` is given that part, *verified* `a2a_agents.py:640`, `a2a_tools.py:902`);
  - card details;
  - the reasons.
- **`scrub_hosts`, in the log record factory**: on every argument and message, apart from an argument that is exactly an agent's name. The factory cleans each argument on its own (*verified*), and the service logs an agent's name as an argument (`"Agent %s: …"`), so a host that is also an agent's name is kept where it is the name (FR-023).
- **`scrub_hosts`, on the libraries' own records**: `httpcore` writes `host='<h>' port=<p>` at DEBUG level, which today only `scrub_ports` hides (*verified*).
- **`scrub` only**:
  - a console run's events, by the answer of 2026-11-30;
  - an agent's own replies and progress, which are not searched for an address at all (005 FR-028).

The early return in `scrub` for text without `:` or `('` (`addresses.py:276`, *verified*) stays in `scrub` and is not in `scrub_hosts`.

**Rationale**: a host's bare name may be an ordinary word or an agent's name. The places where removing it could take out a word nobody meant are exactly the ones the clarification and FR-023 exclude.

## R13. The Agents routes

**Decision**: these routes change, and their contract is [contracts/agents-api.md](contracts/agents-api.md):

- **`POST /agents`** takes `token`, optional.
- **`PATCH /agents/{id}`** takes `token`, whose meaning depends on how it is sent:
  - left out: the token is kept;
  - a string: the token is replaced;
  - `null`: the token is removed.

  The LLM profile routes refuse `null` for a key (`schemas.py:503-513`, *verified*), because a profile cannot be without one. An agent can, and FR-008 asks for removal.
- **An agent's answer** gains:
  - `token_hint`: the last four characters, or null when the agent has no token;
  - `credential`: what its card asked for at the last read, `none`, `bearer`, or `other`, or null before a read.

  "The token is not used" is `token_hint` with `credential: none`, and the console says it.
- **New refusals**:
  - 409 `secret_not_configured`;
  - 409 `token_not_allowed` (R9);
  - 422 `invalid` for a token that breaks FR-006, and for an address that is neither local nor at an agent host, each with the rule in its message.
- **New reasons in `agent_unusable` and `AgentCheck`**: `credential_missing`, `card_needs_credential`, `credential_unreadable`, `credential_is_callers`, `certificate`, `host_forbidden`, `name_unresolved`, as contracts/agents-api.md lists them.

A refusal of a request that carried a token never repeats it:
- the request models keep `hide_input_in_errors`, and a token is a `SecretStr` from the moment it is read;
- the route's errors are its own sentences.

The routes keep `refuse_other_origins` (FR-026).

`specs/005-web-delegate-agents/contracts/openapi.yaml` is the file `tests/test_agents_address_nowhere.py` checks the routes against (*verified*, `:1261`). The additions go into it, marked "Added by feature 006", in the phase that builds them, as feature 010 did. Writing them now would fail that test before the routes exist.

## R14. The console

**Decision**: the Agents form gains a token field. It takes its form from the profile form's key field (`components/models/profile-form.tsx:407-424`, *verified*):
- `type="password"` and `autoComplete="off"`;
- empty when the form opens;
- "Leave empty to keep the stored token" when the agent has one, and "Enter the token again" when it cannot be read.

A **Remove token** control sends `null` after a confirmation. The confirmation says that an agent whose card asks for a token cannot be used without one (FR-010).

**The move confirmation** (`agent-form.tsx:149-216`, *verified*) says whether the token will be kept (path only) or discarded (scheme, host, or port), unless a new one is typed (FR-011).

**A confirmation before a token goes in clear** (FR-019) is asked when all of these hold:
- the address's scheme is `http`;
- its host is not `localhost` or a loopback IP address;
- a token is typed, or one is stored and kept.

The console uses the address the operator typed, so it makes this one check of its own. The service makes the same check when it logs its warning, and accepts the request either way (FR-019).

**The card** says:
- "Token ends in XXXX" (as `profile-card.tsx:175` does for a key);
- whether the agent asks for a token;
- "Token not used: the agent asks for no credential" when that is so.

Nothing typed is kept once the form is sent or closed. The form already clears itself (*verified*), and the field joins what it clears.

**Rationale**: the console is a client of the API (principle III). The one check it makes of its own only decides whether to ask the operator, and the service holds to the same rule without the console.

## R15. The stand-in agent

**Decision**: `tests/a2a_stub.py` gains:
- a required token: a 401 when it is missing or wrong, optionally on the card too;
- a record of each request's `Authorization` header on the stand-in itself;
- a redirect on the JSON-RPC route;
- a card whose interface names another host or scheme;
- an answer that repeats the token it was sent.

Today it can only declare a token on its card (`stub_card(security=True)`, `:443-449`, *verified*). As a process, it takes `--token` and `--host`, so that a manual run can serve it under a name other than loopback (quickstart).

In the test process every host reaches the stand-in, because `make_a2a_app` routes by name or address (`conftest.py:270`, *verified*). That is how a remote address is tested without a network. The tests of `CheckedBackend` and of trust use a resolver and an inner backend of their own (R16).

## R16. Service tests

- **The suite**: every user story through FastAPI's test client with the stand-in in process, no network, no Postgres (FR-029). A new file per area, listed in the plan's map.
- **Where a connection leads**: `CheckedBackend` with a resolver seam and a fake inner backend covers:
  - each forbidden kind and its other spellings (IPv4-mapped, `0.0.0.0/8`, `[::]`, `169.254.169.254`, `fe80::1`);
  - a name that led elsewhere at an earlier connection (SC-014).
- **Trust** (SC-013): a socket test with two TLS listeners on loopback whose certificates are signed by an authority the test makes with `cryptography` (installed, *verified*):
  - with `SSL_CERT_FILE` naming that authority, the first is reached;
  - a second, whose certificate names another host, is refused with `certificate`.

  The forbidden-destination check is passed in this test by its inner-backend seam, since the listener is on loopback.
- **Proofs**:
  - `tests/test_agent_tokens_nowhere.py` is new and modelled on `test_llm_secrets_nowhere.py`. It searches everything returned, streamed, kept in a thread or with a task, kept in the list of threads, and logged at any level, for two recognizable tokens. It uses `sk-recognizable-key-0001` and `sk-recognizable-other-0002` from `tests/nowhere.py`, which `.gitleaks.toml` already lets through and which meet FR-006 (*verified*).
  - `test_agents_address_nowhere.py` (with `CONTRACT`), `test_thread_index_nowhere.py`, and `test_telemetry_nowhere.py` gain a remote host and the tokens. The host differs from every agent's name (FR-029).
  - `tests/nowhere.py` gains `no_host(texts, *hosts)`, which searches by whole name, as `holds_port` searches by whole number.
- **Migrations**: migration 3, with its checksum in `RELEASED`, applied by `tests/integration/test_migrations_postgres.py`.

## R17. Web tests

- Vitest for the form, the card, the confirmations, and `lib/agents.ts`.
- Playwright (`web/e2e/agents-token.spec.ts`, new) for User Story 3's console part: add with a token, the card's hint, replace, remove, the clear-text confirmation, and a move's two confirmations. The service's answers are handed to the page through `web/e2e/api.ts`, as every spec does.

## R18. Compatibility (FR-028)

With no agent host and no token, these change:
- **A card that declares a credential and requires none** was refused by `card_code` and is now usable (FR-012). The tests of `card_code` that expect `auth_required` for such a card change; one that requires a credential keeps `auth_required`.
- **The sentence of `auth_required`**, which tests and the e2e helper constants match (`web/e2e/api.ts:528-546`, *verified*).
- **The TLS context of every agent**: certifi's bundle is replaced by the machine's. An agent over `https` whose certificate only certifi trusts would stop being reachable. The plan's rollout says so.

Nothing else changes for such a deployment:
- the address rule is the same with an empty list;
- the scrubber's new group is empty;
- the new columns are null or 0.

## Not verified

- An agent over `https` reached through `CheckedBackend` on a real network. It is verified on loopback with the seam, and on the image only for the trust store.
- How the SDK's interceptor behaves for `message/stream` after a reconnect. The service does not reconnect a stream, so it is not exercised.
- Names in another alphabet beyond the ASCII-only rule. They are refused unless written as `xn--`, and no conversion is tested.

## Known and not covered

- **DNS rebinding of the service's own API** by an allowed name. The forbidden-destination check stops the agents' client from reaching loopback, and `AllowedHosts` holds the API to its names. Neither stops a name in the list from leading to another address on the deployment's network, which is the deployment's to vouch for (spec, Edge Cases).
- **Two names for one remote host** are two destinations (spec, Edge Cases).
- **A refusal met by another instance** is met again there once (R10).
