# Tasks: Delegate Agents on Other Machines, with a Credential

**Input**: Design documents from `/specs/006-remote-agent-credentials/`

**Prerequisites**: plan.md, spec.md, research.md (R1 to R18), data-model.md, contracts/settings.md, contracts/agents-api.md, quickstart.md, checklists/requirements.md and checklists/security-reliability.md (every item ticked).

**Tests**: included, for three reasons:
- FR-029 asks for automated tests of the service and the console that need no network and no agent installed or running, with the stand-in agent able to ask for a token and to refuse one. It also asks for an end-to-end test of the console's part of every user story, and a search for a recognizable token and a recognizable remote host everywhere.
- Principle V asks that new behavior ship with tests.
- The plan's "Requirement to test map" names the file for each requirement.

In each phase the test tasks come first: write them, watch them fail, then implement. An end-to-end task comes after the code it drives.

**Organization**: tasks follow the plan's five phases, which are the order the feature is built and merged in (plan, "Why this order"). That order differs from the user stories' priority order:
- **Request 1** (Phase 2 here) builds where an agent may be, with the connection's check and the removal of a remote host, before any token exists. It is foundational for all four stories.
- **Request 2** (Phase 3) builds User Story 1, together with the parts of User Story 2 that do not involve a refusal (who is sent a token, on which requests, and where), because a token cannot be sent before those rules hold.
- **Request 3** (Phase 4) builds the rest of User Story 2, the refusals.
- **Request 4** (Phase 5) builds User Story 3.
- **Request 5** (Phases 6 and 7) holds User Story 4's full proofs and the polish.

User Story 4's proofs are not left to the end. Each request extends them for what it opens, and Phase 6 runs them over everything.

Research references (R1 to R18) point at research.md. Checklist findings (F1 to F7) point at checklists/security-reliability.md.

**When each setting arrives.** Each is added in the request that first reads it, and goes into `.env.example` with it (contracts/settings.md):
- `FREYJA_A2A_AGENT_HOSTS` in request 1;
- the `token` field of an entry of `FREYJA_A2A_AGENTS` in request 2.

Terms used below:

- **Local**: an address whose host is `localhost` or a loopback IP address. **Remote**: any other.
- **An agent host**: an entry of `FREYJA_A2A_AGENT_HOSTS`, `host:port`.
- **The stand-in agent**: `tests/a2a_stub.py`, reached in the test process through `make_a2a_app` in `tests/conftest.py`, where every host reaches it (R15).
- **The checked transport**: `CheckedTransport` with `CheckedBackend`, in `src/freyja_agent/delegates/agent_transport.py` (R3).
- **The two tokens**: `sk-recognizable-key-0001` and `sk-recognizable-other-0002` (`KEY` and `NEW_KEY` in `tests/nowhere.py`). `.gitleaks.toml` lets them through by exact pattern, and they meet FR-006. That file is not changed.
- **The recognizable host**: `remote-agents.example`, at port `9443`. It differs from every agent name a test uses, so that a search for it never finds a name (FR-029). Tests use the agent names `stub` and `alpha`.
- **The link key**: `<id>:<address_version>:<token_version>` (R7). **The ref**: `<id>:<address_version>`, unchanged.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: which user story this task belongs to (US1 to US4)
- Every task names the file it touches

## Path Conventions

Two projects in one repo:
- the service, in the src layout (`src/freyja_agent/`, `tests/`, repo-root files);
- the web app, under `web/` (`web/components/`, `web/lib/`).

Web unit tests are `*.test.ts` and `*.test.tsx` files under `web/__tests__/`, which follows the layout of the code it covers. End-to-end tests are `*.spec.ts` files under `web/e2e/`.

## Pull requests

Each pull request goes to GitHub with a matching merge request on GitLab. Each is built on a branch recreated from the latest `main`, and leaves both suites passing and the README and `docs/` true. With no agent host and no token configured, each leaves the service behaving as before the feature, apart from what FR-028 lists.

Request N is the plan's phase N. The task phases are numbered one higher, since Phase 1 is the setup.

| Request | Plan phase | Task phases | Tasks | What it delivers |
|---|---|---|---|---|
| 1 | 1 | Phase 1 and Phase 2 | T001 to T024 | Agent hosts, remote addresses, the connection's check, the machine's trust, a remote host removed everywhere |
| 2 | 2 | Phase 3 | T025 to T047 | User Story 1, and User Story 2 apart from refusals: environment agents' tokens, sent only when the card asks and only to its agent (the MVP) |
| 3 | 3 | Phase 4 | T048 to T060 | User Story 2's refusals |
| 4 | 4 | Phase 5 | T061 to T079 | User Story 3: saved agents' tokens in the console |
| 5 | 5 | Phases 6 and 7 | T080 to T091 | User Story 4's proofs over everything; the quickstart walked; the documents read against the code |

`/speckit-converge` follows request 5.

## Standing rules for every task

- **Approval (principle I, FR-024).** The gate, its three decisions, `api/decisions.py`, a resume's validation, and the classification of an agent's tools are not changed. Whether a message pauses is decided by the agent's own mode and the switch (005 FR-022 as amended by 010 FR-003). A token, a host, or a card's credential never reaches the gate. A test that shows a message reached an agent asserts it reached it once, and only after a person approved it where the agent's mode or the switch is Manual.
- **Where a token may go (FR-013, FR-014).**
  - A token goes only in the `Authorization` header, as `Bearer <token>`, to the scheme, host, and port of its agent's configured address, and only when the card read at the last connect asks for a bearer token (R5, R6).
  - The card's own request never carries it.
  - No task adds the token to a client's default headers or to `httpx.Auth`.
- **Where a connection may go (FR-005a).** Every remote agent's connection goes through the checked transport. No code path opens a connection to a remote agent another way. Name resolution is `anyio.getaddrinfo`, never `socket.getaddrinfo` in async code.
- **Trust (FR-018).** No `verify=False`, and no setting or code path that turns verification off or adds an authority.
- **Fixed rules (principle VI).** Whether an address is accepted, whether a destination is allowed, what a card asks for, and whether a token equals a caller's are each decided by fixed code on configured or stored values, before any request is sent.
- **Secrets (principle IV, FR-020, FR-021).**
  - A token is a `SecretStr` from the moment it is read, in settings, request bodies, records, and links.
  - It is never in a log line at any level, an answer beyond `token_hint`, a stream, a thread, a task's progress, the list of threads, telemetry, or an error.
  - A request model that takes one keeps `hide_input_in_errors`.
  - Text that may hold one goes through `TOKENS.scrub` before it is cut, kept, shown, or logged.
- **Addresses (FR-023, AGENTS.md conventions).** A remote host by itself is removed with `SCRUBBER.scrub_hosts` from what the service words, from reasons, and from log records, never from an agent's own replies or progress, and never from a console run's text other than whole addresses. An agent's name is never removed because it equals a host.
  - A new route or log line about agents is added to `tests/test_agents_address_nowhere.py`, with a new refusal code also added to its table `CONTRACT`.
  - A new log line about tokens is added to `tests/test_agent_tokens_nowhere.py`.
- **Feature off (FR-003, FR-028).** With `FREYJA_A2A_AGENT_HOSTS` unset and no token, no route, answer, table row, or log line differs from `main`, apart from FR-028's three exceptions:
  - the reasons for a card that asks for a credential;
  - a card that declares a credential and requires none is usable;
  - the machine's trust store.

  Run `uv run pytest` at the end of every phase. An existing test may change only where a task names it. Any other existing test that fails is a defect of that phase.
- **The contract.** `specs/005-web-delegate-agents/contracts/openapi.yaml` gains the additions of contracts/agents-api.md, each marked "Added by feature 006", in the task that builds the route or field, and never before it (R13).
- **SQL.** Every statement is a fixed string with bound parameters. One composed with psycopg's `sql` module carries `# nosemgrep: <rule id>` with its reason (AGENTS.md). A migration is appended to `MIGRATIONS` and never edits an earlier one. Its checksum goes into `RELEASED`, and `tests/integration/test_migrations_postgres.py` is run for it.
- **Async.** No blocking I/O in async code (`ASYNC` rules). No new Ruff suppression.
- **Ask the owner first** before changing any of: a dependency in either lock file, a CI file, `pyproject.toml`, `web/vitest.config.mts`, `.gitleaks.toml`, `web/playwright.config.ts`, the constitution. No task here changes one of them.
- **Private names.** The one private name the feature relies on is httpx's `_pool` attribute, which `CheckedTransport` sets (R3). T005 pins it. Nothing is imported from a private module of Deep Agents.
- **Web.** Before writing code under `web/`:
  - Read `web/AGENTS.md`. No Server Action, Route Handler, `use cache`, or clock read during render.
  - A token field is `type="password"` and `autoComplete="off"`, and is never put in a URL, local storage, or a log.
  - Files under `web/components/ui/` are not edited by hand.
  - Unit tests stub `fetch`. End-to-end tests hand the page the service's answers through `web/e2e/api.ts` and never need the service.
- **Hand checks.**
  - Never start the service from the owner's `.env`, never hand ARTEX work, and never print a value from `.env`.
  - A check instance runs from an environment file built from `.env.example` (chmod 600, deleted afterwards). It has no `FREYJA_A2A_AGENTS`, `FREYJA_MCP_SERVERS`, model, provider, or LangSmith variable.
  - Its own values:
    - `FREYJA_PORT=8030`;
    - `FREYJA_DATABASE_URI` to the database `freyja_check_006` in the compose Postgres on port 5434, made with `docker exec freyja-agent-postgres-1 createdb -p 5434 -U freyja freyja_check_006` and dropped afterwards;
    - a fresh `FREYJA_SECRET_KEY`;
    - the stand-in model on 9987, saved and activated as an LLM profile with the id `call-tools`;
    - the stand-in agent on 9988, served on this machine's network address (quickstart);
    - the console on 3030 with `FREYJA_API_URL=http://127.0.0.1:8030`;
    - a scratch workspace (a copy of `workspace/skills`) in the scratchpad.
  - Stop what was started by its port (`fuser -k <port>/tcp`), never by a process pattern. Never stop the compose Postgres, and never use the database `freyja_test`.
- **Git.**
  - Work in the main checkout on the branch `006-remote-agent-credentials`, recreated from the latest `main` for each request.
  - One author per remote: what goes to GitHub is authored and committed as the GitHub account, for the one command, rebases included. The GitLab twin is rebuilt from the latest `vsf/main` under the repository's identity.
  - No `Co-authored-by` line for the other remote, and no AI attribution in a commit, pull request, or merge request.
  - Stage by path, never `git add -A`.
  - Fetch both remotes and rebase on `origin/main` before every push.
- **Review.** Before the first commit of requests 1 to 4, which each touch where a connection or a token may go, the diff is read by an independent reviewer.
  - The reviewer is given the files and the questions, not the conclusions. It is told to read only, to change nothing, and never to run `pnpm` from a copy of `web/`.
  - Each finding is checked against the code before it is acted on.
  - A test added for a finding is shown to fail without the fix.
- **Gates** for every request:
  - the commit hook;
  - the coverage floors (`fail_under` in `pyproject.toml`, the thresholds in `web/vitest.config.mts`);
  - Semgrep as AGENTS.md gives it, with new files staged first;
  - Trivy over the source;
  - `pnpm test:e2e` when `web/` changes;
  - the opt-in Postgres tests against `freyja_test_remote` (T002) when a store or a migration changes.
- **Request descriptions.**
  - Each request's description has the sections Summary, What is new, Decisions I made on your behalf, Review focus, Tests, Gates, and Checked by hand.
  - The Tests section names the tests covering the change.
  - One description serves the pull request and the merge request, so it holds no backslash and no `#` followed by a digit.
  - It describes only the request's own changes.
- **Implementation Notes.** A task that says "record in plan.md" writes under a heading `Implementation Notes` in `specs/006-remote-agent-credentials/plan.md`, created the first time.
  - A name this file gives a function, method, or parameter that is not in the plan may be chosen otherwise. The name chosen is recorded there.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: know the starting point. No code changes.

- [X] T001 Run `uv run pytest --cov` and, in `web/`, `pnpm test:coverage` on the branch as made from `main`, and record the two coverage numbers in plan.md. T087 compares the finished feature with them.
- [X] T002 [P] Make a database of this feature's own for the opt-in Postgres tests: `docker exec freyja-agent-postgres-1 createdb -p 5434 -U freyja freyja_test_remote`. Then show that `FREYJA_TEST_DATABASE_URI=postgresql://freyja:freyja@localhost:5434/freyja_test_remote uv run pytest tests/integration` passes. Never use `freyja_test`, and never stop the container.

**Checkpoint**: both suites pass, unchanged.

---

## Phase 2: Foundational (Blocking Prerequisites, plan phase 1)

**Purpose**: where an agent may be, and where a connection may go, before any token exists:
- `FREYJA_A2A_AGENT_HOSTS`;
- remote addresses for environment and saved agents, with their destination and the `host_not_allowed` reason;
- the checked transport for every remote agent;
- the machine's trust store for every agent;
- a remote host removed by itself from everything the service words and logs.

A card that asks for any credential is still refused as today: no token exists yet.

**⚠️ CRITICAL**: no user story can start before this phase is complete. The connection's check and the removal of a remote host come in the same request that first accepts a remote address, so no request can reach a forbidden destination or leak a host.

### Tests

- [X] T003 [P] Write `tests/test_agent_hosts.py` for the setting (FR-001, R1):
  - **Accepted**: `["A.Example.:443", "10.0.4.7:9000", "[2001:db8:0::7]:9000"]` is kept as `{("a.example", 443), ("10.0.4.7", 9000), ("2001:db8::7", 9000)}`.
  - **A duplicate after normalizing**: `["a.example:443", "A.Example.:443"]` is refused.
  - **Each refused with an error naming `FREYJA_A2A_AGENT_HOSTS` and holding no part of the entry**:
    - `"a.example"` (no port);
    - `"http://a.example:443"`;
    - `"a.example:443/x"`;
    - `"*.example:443"`;
    - `"localhost:9000"`, `"127.0.0.1:9000"`, `"[::1]:9000"`, `"0.0.0.0:9000"`, `"[::]:9000"`, `"169.254.169.254:80"`, `"[fe80::1]:80"`, `"[::ffff:127.0.0.1]:80"`;
    - port 0 and port 65536;
    - a name outside `HOST_NAME` (`"bücher.example:443"`);
    - two equal entries;
    - 51 entries;
    - a value that is not a JSON list of strings.
  - **Empty** by default, and empty changes nothing: every address the tests of `tests/test_addresses.py` accept or refuse today gets the same answer.
- [X] T004 [P] Extend `tests/test_agent_hosts.py` for addresses (FR-002, FR-004, FR-005, R2):
  - **`canonical_address(url, agent_hosts)`**:
    - accepts `https://remote-agents.example:9443/a2a` when `("remote-agents.example", 9443)` is listed;
    - refuses it when only port 443 is listed, with the sentence of contracts/agents-api.md;
    - accepts `https://REMOTE-agents.example.:9443`;
    - accepts `https://remote-agents.example/` when `("remote-agents.example", 443)` is listed;
    - accepts `http://[2001:db8::7]:9000` against `"[2001:db8:0::7]:9000"`;
    - refuses `http://10.0.4.7:9000` when only a name that resolves to it is listed. A test resolver shows that nothing is looked up: it is never called.
  - **`destination`** gives `9998/x` for a local address, as today, and `//remote-agents.example:9443/x` for a remote one. The two never compare equal.
  - **An environment agent at a remote address**:
    - not listed: startup fails naming the agent and the rule, and the error holds neither the address nor the host;
    - listed: it starts.
  - **An environment agent's address with a user name or a password** is refused when the address is remote (FR-007; the token's half is T026).
- [X] T005 [P] Write `tests/test_agent_transport.py` (FR-005a, FR-018, SC-013, SC-014, R3, R4). Drive `CheckedBackend` with a resolver seam and an inner backend that records what it was asked to dial.
  - **Refused**: a name that resolves to `127.0.0.1`, `::1`, `0.0.0.0`, `0.1.2.3`, `::`, `169.254.169.254`, `fe80::1`, `::ffff:127.0.0.1`, `2002:7f00:1::` (6to4 of loopback), or a Teredo address of loopback is refused with `ForbiddenDestination`, and nothing is dialled.
  - **Mixed**: a name that resolves to one allowed and one forbidden address is refused as a whole.
  - **Several allowed addresses** are dialled in order, the next one when the first does not answer (F2).
  - **A name that led to an allowed address at one connection and to `127.0.0.1` at the next** is refused at the second (SC-014).
  - **A connection the pool keeps open** is used again without a new resolution (F6).
  - **Time**: a resolver that never answers is bounded by the request's `asyncio.timeout` (F1).
  - **`connect_unix_socket`** is refused.
  - **An `CheckedTransport`'s** connection pool is a `CheckedBackend` pool. This test pins httpx's `_pool` and fails when an httpx upgrade stops using it.
- [X] T006 [P] Extend `tests/test_agent_transport.py` with trust (FR-018, SC-013, R4, R16).
  - **Setup**: make an authority and two certificates with `cryptography`, one for `remote-agents.example` and one for `other.example`. Serve each on a TLS listener on loopback.
  - **Seams**: point `SSL_CERT_FILE` at the authority with `monkeypatch`. Pass the forbidden-destination check with the inner-backend seam: the test's resolver maps `remote-agents.example` to `192.0.2.10`, and its inner backend dials the listener.
  - **Expected**:
    - the first listener's card is read;
    - the second is refused, and the cause chain holds `ssl.SSLCertVerificationError`;
    - without `SSL_CERT_FILE`, the first is refused too.
  - **Local agents**: a local agent's transport also verifies against the machine's store, not certifi.
- [X] T007 [P] Extend `tests/test_agents_api.py` and `tests/test_saved_agent_store.py` for saved agents at remote addresses (FR-002, FR-004, FR-005, SC-007).
  - **Add and move** at an agent host succeed. Each also succeeds without the host listed again in the request.
  - **An add or a move elsewhere** is refused with 422 `invalid` and the rule. Nothing is saved, and the stand-in's record shows no request for that host.
  - **Two saved agents**, one at `http://127.0.0.1:9443/x` and one at `http://remote-agents.example:9443/x`, are both saved: their destinations differ.
  - **Two saved agents at `http://remote-agents.example:9443/x` and `http://REMOTE-agents.example.:9443/x`**: the second is refused as `address_taken`.
  - **In `tests/test_agents_startup.py`**:
    - a saved remote agent whose host is not listed at a start is `not_in_use` with the sentence of `host_not_allowed`;
    - its pending tasks are given up as at a removal;
    - PATCH and check are refused as for any agent not in use, and DELETE is allowed;
    - at a later start with the host listed, it is in use again.
- [X] T008 [P] Extend `tests/test_addresses.py` for `scrub_hosts` (FR-023, R12):
  - **Whole names only**: with `http://remote-agents.example:9443` registered, `scrub_hosts` removes `remote-agents.example` standing alone, followed by a sentence's dot, and in `host='remote-agents.example' port=9443`. It does not remove it inside `xremote-agents.example`, `remote-agents.example-two`, or `a.remote-agents.example`.
  - **`scrub` is unchanged**: it removes the whole address and leaves the bare name.
  - **The record factory**, with an agent named `heimdall` whose host is `heimdall`:
    - keeps the argument `heimdall` of `"Agent %s: %s"`;
    - removes `heimdall` from the second argument when it is a library's text;
    - removes it from an `httpcore` record's message.
  - **A console run's events** (`UnattendedRuns._scrubbed`) keep the bare host and lose the whole address.
- [X] T009 [P] Extend the proofs with the recognizable host (FR-023, SC-006):
  - `tests/nowhere.py` gains `no_host(texts, *hosts)`, which finds a host only as a whole name, as `holds_port` finds a port.
  - `tests/test_agents_address_nowhere.py`, `tests/test_thread_index_nowhere.py`, and `tests/test_telemetry_nowhere.py` each gain one saved agent and one environment agent at the recognizable host, and run `no_host` beside `no_address` over everything they already search.
  - The saved agent's address may appear only in `url` of the Agents routes' answers. The environment agent's appears nowhere.

### Implementation

- [X] T010 Add `a2a_agent_hosts: frozenset[tuple[str, int]]` to `Settings` in `src/freyja_agent/config.py`, read from `FREYJA_A2A_AGENT_HOSTS` with `NoDecode` and a validator (R1).
  - Strip, lowercase, and drop one trailing dot from each entry.
  - Split `host:port`, with IPv6 in brackets.
  - Accept an IP address in its compressed form, or a name matching `HOST_NAME`.
  - Refuse every form T003 lists, with one error that names the setting and not the entry.
  - The maximum is 50.
- [X] T011 Change `canonical_address(url)` and `destination(url)` in `src/freyja_agent/config.py` (R2).
  - `canonical_address` takes the agent hosts as an argument. It accepts a host that is local, or a `(host, port)` that is listed, with the scheme's usual port when none is written. Its refusal sentence for any other host is the one in contracts/agents-api.md.
  - `destination` gives `//<host>:<port><path>` for a remote address and keeps `<port><path>` for a local one.
  - Every caller passes `settings.a2a_agent_hosts` or the registry's copy: `api/agents.py`, `delegates/agent_registry.py` (`_destination`), and the saved-agent store if it calls either.
- [X] T012 Move the locality check of `A2aAgentConfig._local_address` in `src/freyja_agent/config.py` to a `Settings` model validator, which runs after every field is read (R2).
  - Each environment agent's address must be local or at an agent host.
  - A remote address must not carry a user name or a password.
  - The error names the agent and the rule, never the address.
  - The scheme check stays in `A2aAgentConfig`.
- [X] T013 [P] Create `src/freyja_agent/delegates/agent_transport.py` (R3, R4):
  - `ForbiddenDestination(httpcore.ConnectError)`, whose message is fixed and holds no host or address;
  - `CheckedBackend(inner, resolve=anyio.getaddrinfo)`, implementing `httpcore.AsyncNetworkBackend`:
    - `connect_tcp` resolves and judges every address. It unwraps IPv4-mapped, 6to4, and Teredo addresses, and treats `0.0.0.0/8` as unspecified.
    - It refuses when any address is loopback, unspecified, or link-local.
    - Otherwise it dials the addresses in order through `inner`, the next one on a connect error.
    - `connect_unix_socket` raises `ForbiddenDestination`.
    - `sleep` is delegated to `inner`.
  - `trusted_context()`, returning `ssl.create_default_context()`;
  - `CheckedTransport(httpx.AsyncHTTPTransport)`, whose `__init__` calls the base and then sets `self._pool = httpcore.AsyncConnectionPool(ssl_context=trusted_context(), network_backend=CheckedBackend(httpcore.AnyIOBackend()))`. The private attribute gets a comment that gives the reason and names the test that pins it.
  - Describe the module in `src/freyja_agent/delegates/AGENTS.md`.
- [X] T014 Change `default_transport(name, url)` in `src/freyja_agent/delegates/a2a_agents.py`:
  - an `CheckedTransport` for a remote address;
  - `httpx.AsyncHTTPTransport(verify=trusted_context())` for a local one.

  `read_card_at` and every link already take their transport through it (R3, R4).
- [X] T015 Add `host_not_allowed` to `AgentRegistry._why_not_in_use` in `src/freyja_agent/delegates/agent_registry.py`, with the sentence of contracts/agents-api.md and the existing warning about agents not in use (FR-004). The registry holds the agent hosts it was given at start.
- [X] T016 In `src/freyja_agent/delegates/addresses.py`, give the address scrubber the remote hosts of the addresses it is told, and add `scrub_hosts(text)` as R12 gives it.
  - Without the early return for text without `:` or `('`.
  - Boundaries are those of `_HOST_AND_PORT`, with a dot that ends a sentence allowed.
  - `_rebuild` replaces the host set whole, as it does the others.
- [X] T017 In `src/freyja_agent/delegates/addresses.py`, have the record factory apply `scrub_hosts`:
  - to the message;
  - to each argument, apart from one that is exactly a known agent name;
  - to the formatted traceback.

  The registry tells the scrubber every agent name it makes a link for or lists as not in use (R12).
- [X] T018 Apply `scrub_hosts` where the service words text about an agent (R12):
  - `AgentLink.describe` in `src/freyja_agent/delegates/a2a_agents.py`, on the part that came from a library or an agent, before it is put into a sentence;
  - card details, through `cleaned` in `src/freyja_agent/delegates/agent_cards.py`;
  - the worker's `_describe` in `src/freyja_agent/delegates/delegation_worker.py`;
  - a run's error kept in and read from the list of threads (`src/freyja_agent/runtime/unattended.py` `_ended`, `src/freyja_agent/api/thread_index.py`).

  `UnattendedRuns._scrubbed` keeps `scrub`.
- [X] T019 Add `FREYJA_A2A_AGENT_HOSTS` to `.env.example`, with its rule, an example, and a sentence saying it is not `FREYJA_ALLOWED_HOSTS`. Name it in `src/freyja_agent/AGENTS.md`, and change that file's description of `A2aAgentConfig` from "a loopback `url`".
- [X] T020 Update `docs/agents.md` and the README's Configuration table:
  - an agent may be at an agent host;
  - every connection to a remote agent is checked;
  - certificates are checked against the machine's trust store.

  Remove every statement that agents must be on this machine. Update `specs/003-a2a-agent-delegation/contracts/agent-config.md` for the address rule.
- [X] T021 Run `tests/test_agents_md.py`, the whole suite, and the Postgres tests against `freyja_test_remote`.
- [X] T022 Have an independent reviewer read the diff as the standing rules give it. Ask:
  - whether any path reaches a remote agent without the checked transport;
  - whether a forbidden destination can be reached by any spelling;
  - whether a remote host can reach a log line, an answer, a stream, a thread, or the list of threads;
  - whether an agent's name can be removed.

  Act on findings as the rules say.
- [X] T023 Check by hand, on a check instance:
  - the service starts with `FREYJA_A2A_AGENT_HOSTS` set;
  - it refuses to start with an environment agent at a host that is not listed, naming the agent and not the host;
  - an add through `POST /agents` at a host that is not listed is refused.

  The quickstart's sections need the stand-in's `--host` (T034) and are walked from request 2.
- [X] T024 Record in plan.md the names chosen and anything built differently.

**Checkpoint**: request 1. An agent on another host, at an allowed host and port, can be handed work when its card asks for no credential. No connection reaches a forbidden destination, and no remote host leaves the service outside the Agents routes' `url`.

---

## Phase 3: User Story 1 - Hand work to an agent that runs somewhere else (Priority: P1) 🎯 MVP

**Plan phase 2.** It also covers User Story 2's rules on who is sent a token, on which requests, and where: FR-012 to FR-015, scenarios 1 to 4, 6 to 10, and 12. Its refusals are Phase 4.

**Goal**:
- an environment agent may have a token;
- a card's credential requirements decide whether it is sent;
- it is sent on every request after the card, only to its agent;
- it appears nowhere.

**Independent Test**: quickstart.md section 1, and section 2 steps 2 to 4. `tests/test_agent_credentials.py` and `tests/test_agent_tokens_nowhere.py`.

### Tests for User Story 1

- [X] T025 [P] [US1] Extend `tests/a2a_stub.py` (R15):
  - **`make_stub(token=None, card_token=False, redirect_rpc_to=None, card_host=None, card_scheme=None, repeat_token=False)`**:
    - with `token` set, every JSON-RPC request without `Authorization: Bearer <token>` is answered 401, and with `card_token` the card too;
    - the card then declares an HTTP bearer scheme and requires it.
  - **`StubRecord.headers`** keeps each request's path and whether it carried an `Authorization` header, with that header's value compared, never kept as text.
  - **`redirect_rpc_to`** answers the JSON-RPC route with a 307.
  - **`card_host` and `card_scheme`** make the card's interface name another place.
  - **`repeat_token`** puts the received token into a reply, a working status's message, and an error.
  - **As a process**, `--token` and `--host`. The stand-in prints each request's path and "with Authorization" or "without", never the value.
  - **`tests/test_a2a_stub_cards.py`** covers the new card shapes.
- [X] T026 [P] [US1] Extend `tests/test_agent_hosts.py` for an entry's token (FR-006, FR-007, R9). Each refusal stops startup with an error that names the agent and holds no part of the token:
  - a token of 15 characters;
  - one of 4,097;
  - one with a space, with a tab, or with a non-ASCII character;
  - an empty one;
  - a token on an entry whose address carries a user name, local or remote;
  - with `FREYJA_A2A_SERVER=true` and a caller whose token is `sk-recognizable-key-0001`, an agent with that token.

  With the feature off, the same token is accepted, since no caller is in force.
- [X] T027 [P] [US1] Write `tests/test_agent_credentials.py` for `card_credential` (FR-012, R5).
  - **Answers `none`**:
    - no requirement;
    - a declared bearer scheme not required;
    - a requirement whose one alternative names nothing.
  - **Answers `bearer`**:
    - a required `bearer` scheme;
    - `Bearer` in another case;
    - alternatives "bearer or nothing";
    - a skill that requires bearer while the card requires nothing;
    - alternatives "bearer or an API key": the bearer token is enough.
  - **Answers `other`**:
    - an API key;
    - OAuth 2;
    - OpenID Connect;
    - mutual TLS;
    - HTTP `basic`;
    - a required scheme that is not declared;
    - bearer and an API key together in one alternative;
    - a skill that requires an API key.
  - **A v0.3 card** parsed by the SDK, with `security` and a skill's `security`, gives the same answers.
- [X] T028 [P] [US1] Extend `tests/test_agent_credentials.py` with the stand-in (FR-013, FR-014, FR-015, FR-025, SC-003, SC-004).
  - **An environment agent with `token=KEY` and a stand-in that asks for it**: its record shows the header on the hand-off's `message/send` and `message/stream`, an answer, a cancel, the hand-off's `tasks/get` polling, the worker's `tasks/get`, and `_already_ended`, and shows no header on the card request.
  - **The same agent with a stand-in that asks for none**: no request carries a header. `GET /agents` gives `token_hint` `0001` and `credential` `none`.
  - **A stand-in that asks for a token while none is configured**: the agent is unreachable with `credential_missing`, and only the card was requested.
  - **A card whose interface names another host, or `https` in place of `http`**: every request still goes to the configured scheme, host, and port, with the header.
  - **A stand-in that redirects its RPC route**: the redirect is not followed, and the target's own stand-in records no request.
  - **The origin hook** refuses a request with an `Authorization` header to another origin, driven directly on the link's client.
  - **A check and an add** read the card and nothing else, also with `HTTPS_PROXY` and `HTTP_PROXY` set, which no request goes through (FR-025).
  - **The warning of FR-019**: an environment agent with a token at `http://remote-agents.example:9443` logs it at start, naming the agent and holding neither the host nor the token.
  - **A stand-in that starts asking for a token between two connects** is not sent one before the second connect, and is unusable after it when no token is configured.
- [X] T029 [P] [US1] Write `tests/test_agent_tokens_nowhere.py` (FR-020, FR-021, SC-005).
  - **Setup**:
    - an environment agent with `KEY` at the recognizable host;
    - a stand-in with `repeat_token=True`;
    - runs that complete, pause, and fail;
    - a console run (feature 007);
    - a task kept pending with progress (feature 008);
    - telemetry on with the in-memory exporter of `tests/test_telemetry_nowhere.py`.
  - **Search**, with `no_key`:
    - every answer of every route;
    - every stream;
    - the checkpointer (`kept`);
    - the agent task rows and their progress;
    - `GET /threads`;
    - every span and metric;
    - every log record at DEBUG (`logged`).
  - **Expected**:
    - no `KEY` beyond `0001`, and `0001` only in `token_hint`;
    - a token that straddles position 2,000 of a progress text leaves no part of itself (FR-021);
    - the progress kept is cut after the removal.
- [X] T030 [P] [US1] Extend `tests/test_addresses.py` for token groups (R11):
  - `TOKENS.set("callers", ...)` and `TOKENS.set("agents", ...)` are kept apart;
  - `Callers.forget()` leaves the agents' group;
  - the replacement texts are `[caller token]` and `[agent token]`;
  - `install_log_scrubber` cleans a record when only the agents' group is filled.
- [X] T031 [P] [US1] Extend `tests/test_agents_approval.py` and `tests/test_agents_mode.py` (FR-024, SC-008). Run the existing cases of the orchestrator, the subagent, a background run, a console run, and a caller's thread with a remote agent with a token beside a local one of the same own mode. Whether each pauses is the same.
- [X] T032 [P] [US1] Change `tests/test_agent_cards.py`, and update `web/e2e/api.ts`'s sentence constant (R18), for these FR-028 exceptions:
  - `auth_required`'s new sentence;
  - a card that declares and does not require a credential is now usable.

### Implementation for User Story 1

- [X] T033 [US1] Add `token: SecretStr | None = None` to `A2aAgentConfig` in `src/freyja_agent/config.py`.
  - The rule is `CALLER_TOKEN`, renamed `TOKEN` and kept as an alias under the old name.
  - The `Settings` validator of T012 also refuses:
    - a token that breaks the rule;
    - a token on an address with a user name or a password;
    - a token equal to a caller's in force, compared with `hmac.compare_digest`.

  Errors name the agent and the rule (FR-006, FR-007, R9).
- [X] T034 [P] [US1] Implement T025's additions in `tests/a2a_stub.py`, with `--token` and `--host` in `main()`.
- [X] T035 [P] [US1] Create `src/freyja_agent/delegates/agent_tokens.py` with:
  - the rule, imported from `config.py` (`TOKEN`);
  - `token_hint(token)`, the last four characters;
  - `equals_a_callers(token, callers)`.

  Encryption follows in T066 (R8). Describe it in `src/freyja_agent/delegates/AGENTS.md`.
- [X] T036 [US1] In `src/freyja_agent/delegates/agent_cards.py`:
  - add `card_credential(card)` as R5 gives it;
  - change `card_code` to refuse `other` with `auth_required` and its new sentence, and `bearer` without a token with `credential_missing`;
  - keep the answer on the card read, and add `credential_missing` to `CardCode` and `SENTENCES`, worded as contracts/agents-api.md has it.
- [X] T037 [US1] In `src/freyja_agent/delegates/a2a_agents.py`:
  - `AgentLink` gains `token` and `credential`;
  - `_card_and_client` passes a `BearerToken` interceptor (a2a-sdk `ClientCallInterceptor`) to `ClientFactory.create` only when `credential == "bearer"` and a token is held. It sets `service_parameters["Authorization"]`;
  - `agent_http_client` gains a request hook that raises when a request carries `Authorization` to a scheme, host, or port other than the configured ones. Its error holds neither (R6).
- [X] T038 [US1] In `src/freyja_agent/delegates/addresses.py`, give `TokenScrubber` groups and per-group replacement texts. Update `src/freyja_agent/runtime/callers.py` to `TOKENS.set("callers", ...)` and its `forget()` to clear only that group (R11).
- [X] T039 [US1] In `src/freyja_agent/delegates/agent_registry.py`, give each environment agent's link its token, and add every environment agent's token to the `agents` group at start (R11). Log the warning of FR-019 at start for an environment agent with a token at a remote `http` address, naming the agent and holding neither its host nor its token.
- [X] T040 [US1] Clean agents' tokens from text (FR-021, R11):
  - in `src/freyja_agent/delegates/a2a_agents.py`:
    - `describe`, tokens before the cut;
    - `progress_text` and `kept_progress`, tokens before the 2,000-character cut and before the comparison of 008 FR-003;
    - the progress put on the stream;
  - in `src/freyja_agent/delegates/a2a_tools.py`, a reply and an outcome (`a2a_result_text`, `_record`, `outcome_text`);
  - in `src/freyja_agent/delegates/agent_cards.py`, card details;
  - in `src/freyja_agent/runtime/unattended.py`, `_scrubbed`;
  - in the list of threads (`runtime/unattended.py` `_ended`, `api/thread_index.py`);
  - in `src/freyja_agent/api/received.py`, `ReceivedTasks.clean`, both groups.
- [X] T041 [US1] Add `token_hint` and `credential` to `Agent` in `src/freyja_agent/api/schemas.py`, filled for environment and saved agents in `src/freyja_agent/api/agents.py`. Saved agents give null until request 4.
  - Add `credential_missing` to `AgentCheck.reason` and to `agent_unusable`.
  - Write both into `specs/005-web-delegate-agents/contracts/openapi.yaml`, marked "Added by feature 006".
- [X] T042 [P] [US1] Give `web/lib/agents.ts`'s `Agent` type `token_hint` and `credential`, and the new reason, so the console's types follow the contract. The console shows them in request 4.
- [X] T043 [US1] Document the entry's `token` in `.env.example`, `docs/agents.md`, the README's Configuration table, and `specs/003-a2a-agent-delegation/contracts/agent-config.md`:
  - when it is sent;
  - that a card asking for one is now usable with it;
  - `auth_required`'s new meaning.
- [X] T044 [US1] Run the whole suite, `pnpm test`, and `tests/test_agents_md.py`.
- [X] T045 [US1] Have an independent reviewer read the diff as the standing rules give it. Ask:
  - whether any request can carry the token to a card, another origin, a redirect, or an agent whose card asks for none;
  - whether any text the service keeps or gives can hold a token;
  - whether `Callers` and agents can erase each other's tokens.
- [X] T046 [US1] Walk quickstart.md section 1 and section 2 steps 2 to 4 by hand on a check instance by the standing rules, with their ports in place of the quickstart's, and correct the quickstart where it differs.
- [X] T047 [US1] Record in plan.md the names chosen and anything built differently.

**Checkpoint**: request 2, the MVP. A deployment hands work to an agent on another host with its token, which is sent only when the card asks, only to its agent, and is found nowhere.

---

## Phase 4: User Story 2 - A token goes to the agent it belongs to, and nowhere else (Priority: P2)

**Plan phase 3.**

**Goal**:
- every refusal of a credential, and every failure of the connection, has its fixed reason;
- a refused hand-off, answer, or cancel becomes an error result and is not sent again;
- the worker stops reading a refused agent's tasks until FR-017 lets it;
- the log lines of FR-027. The warning of FR-019 came in request 2 (T039).

**Independent Test**: quickstart.md section 2 step 1. `tests/test_agent_refusals.py`.

### Tests for User Story 2

- [X] T048 [P] [US2] Extend `tests/test_agent_cards.py` for `failure_code(exc)` (R10). Build each cause chain the way a2a-sdk 1.3.0 and httpx 0.28.1 raise it:
  - `A2AClientError` from an `HTTPStatusError` 401 or 403 gives `credential_refused` when a token was sent, and `undeclared_credential` when the card asks for none;
  - the card's GET answered 401 or 403 gives `card_needs_credential`;
  - `httpx.ConnectError` from `httpcore.ConnectError` from `ssl.SSLCertVerificationError` gives `certificate`;
  - from `ForbiddenDestination` it gives `host_forbidden`;
  - from `socket.gaierror` it gives `name_unresolved`;
  - any other gives None, so the 005 handling applies.
- [X] T049 [P] [US2] Write `tests/test_agent_refusals.py` (FR-016, FR-017, SC-009, SC-012). Use a stand-in that asks for `KEY` and an agent given `NEW_KEY`.
  - **Hand-off**:
    - it gives an error result naming the agent with the sentence of contracts/agents-api.md;
    - the run goes on;
    - the stand-in records one message request;
    - `GET /agents` gives `unreachable` with `credential_refused`.
  - **Cancel and answer**: the same, and a cancel no longer reads as "could not be reached".
  - **A pending task's check**:
    - the worker records one refused `tasks/get`;
    - over the following ticks the stand-in records none;
    - the task stays pending, and is given up at the maximum age.
  - **After a message a run sent is accepted**, the worker reads the task again.
  - **A new registry**, as at a restart or a token change, reads it again.
  - **The hand-off's own polling**, after an acknowledgement, stops at a refusal and leaves the task pending.
  - **A stand-in whose card asks for nothing and that answers 401**: `undeclared_credential`, and no token is sent to it.
  - **An agent that asks for a token, with none configured**: no request but the card's, and its tasks stay pending.
  - **Each reason of contracts/agents-api.md is reached once**: `card_needs_credential`, `certificate` (with T006's listeners), `host_forbidden`, `name_unresolved`. Each sentence holds no token, address, host, or library text.
  - **The catalog's `error`** is the same sentence.
- [X] T050 [P] [US2] Extend `tests/test_agent_refusals.py` for the log lines (FR-027):
  - each refusal is logged naming the agent;
  - an agent unusable for each reason is warned about at start and when found;
  - none of these lines holds a token or the host;
  - add each line to `tests/test_agents_address_nowhere.py` and `tests/test_agent_tokens_nowhere.py`.

### Implementation for User Story 2

- [X] T051 [US2] Add `failure_code(exc)` and the codes and sentences of contracts/agents-api.md to `src/freyja_agent/delegates/agent_cards.py`.
  - The codes are `credential_refused`, `undeclared_credential`, `card_needs_credential`, `certificate`, `host_forbidden`, and `name_unresolved`.
  - Use them in `read_card`'s failure mapping, in place of `no_answer` and `no_card` where they apply.
- [X] T052 [US2] In `src/freyja_agent/delegates/a2a_agents.py`:
  - `AgentLink` gains `problem` (a code and its sentence) and `refused`;
  - `mark` takes a problem;
  - `send_message` and `_poll` classify a failure with `failure_code`. A refusal sets `refused` and the problem and is not retried. `_poll` stops and leaves the task pending;
  - an accepted message clears `refused`.
- [X] T053 [US2] In `src/freyja_agent/delegates/a2a_tools.py`:
  - `_record` and `_cancel` give the error results of contracts/agents-api.md for a refusal;
  - a cancel's 401 or 403 is a refusal, not "could not be reached";
  - nothing is sent again.
- [X] T054 [US2] In `src/freyja_agent/delegates/delegation_worker.py`:
  - `_check_all` reads no task of a refused link;
  - `_check` classifies its failure and marks the link refused on a refusal;
  - tasks still reach their maximum age (FR-017).
- [X] T055 [US2] In `src/freyja_agent/delegates/agent_registry.py`, log the FR-027 warnings for each reason, once per agent and reason as today.
- [X] T056 [US2] Add `card_needs_credential`, `certificate`, `host_forbidden`, and `name_unresolved` to `AgentCheck.reason` and `agent_unusable`, and `credential_refused` and `undeclared_credential` to the list's reasons, in `src/freyja_agent/api/schemas.py`. `credential_unreadable` and `credential_is_callers` come with T070. Have the list's `reason` and the catalog's `error` use the problem's sentence.
  - Write the additions into `specs/005-web-delegate-agents/contracts/openapi.yaml`, marked "Added by feature 006".
  - Update `CONTRACT` in `tests/test_agents_address_nowhere.py`.
  - Update `web/lib/agents.ts`'s reasons.
- [X] T057 [US2] Document the reasons, and what to do for each, in `docs/agents.md`.
- [X] T058 [US2] Run the whole suite and `pnpm test`.
- [X] T059 [US2] Have an independent reviewer read the diff as the standing rules give it. Ask:
  - whether a refused request can be sent again;
  - whether the worker can present a refused token on the same instance before one of FR-017's three events;
  - whether a reason can hold text from an agent or a library.
- [X] T060 [US2] Walk quickstart.md section 2 step 1 by hand on a check instance by the standing rules, correct it where it differs, and record in plan.md the names chosen and anything built differently.

**Checkpoint**: request 3. A refused token loses no message, is not presented again by the instance that met the refusal, and is reported in the service's own words.

---

## Phase 5: User Story 3 - Add a remote agent, with its token, from the console (Priority: P3)

**Plan phase 4.**

**Goal**:
- a saved agent's token is entered, replaced, and removed in the console;
- it is stored encrypted under `FREYJA_SECRET_KEY`;
- it belongs to the place it was entered for;
- it reaches the runs that start after a change, and not a run in progress.

**Independent Test**: quickstart.md section 3. `tests/test_agent_tokens_api.py` and `web/e2e/agents-token.spec.ts`.

### Tests for User Story 3

- [X] T061 [P] [US3] Extend `tests/test_migrations.py` with `RELEASED[3]` and the no-other-module check. Extend `tests/integration/test_migrations_postgres.py` to apply migration 3 to a database at migration 2 with saved agents, which keep their rows with `token_version` 0.
- [X] T062 [P] [US3] Extend `tests/test_saved_agent_store.py` and `tests/integration/test_saved_agents_postgres.py` with the token transitions of data-model.md, each moving `token_version`, `version`, and the revision, and giving up no task:
  - enter;
  - replace;
  - remove;
  - a change of the token alone (it counts as a change);
  - a move that changes the scheme, the host, or the port, without a token: discarded;
  - a move that changes the path alone: kept, and `token_version` does not move;
  - a move to another host and back: no token comes back;
  - a stale version: refused.

  The Postgres tests run the same under two pools.
- [X] T063 [P] [US3] Write `tests/test_agent_tokens_api.py` (FR-008 to FR-011, FR-019, FR-020, FR-022, FR-027).
  - **POST with a token** gives `token_hint` `0001`. The stand-in receives it on the next run's hand-off.
  - **POST without a token for a card that asks for one** gives 409 `agent_unusable`, reason `credential_missing`, and saves nothing.
  - **PATCH**:
    - without `token`, the token is kept;
    - with `NEW_KEY`, it is replaced;
    - with `null`, it is removed;
    - with a stale version, 409 `agent_changed`.
  - **Refusals**:
    - with `FREYJA_SECRET_KEY` unset, POST and PATCH with a token give 409 `secret_not_configured`, while a saved agent without one and environment agents work;
    - a token equal to a caller's gives 409 `token_not_allowed`;
    - a malformed token gives 422 `invalid`.

    None of these answers holds the token.
  - **Moves**: to another port whose card asks for no credential, without a token, the token is discarded and the hint becomes null. To another port whose card asks for a bearer token, without a token, the move is refused with 409 `agent_unusable`, reason `credential_missing`, and nothing changes. With a token, the new one is kept. A path-only move keeps it.
  - **Runs**:
    - a run in progress during a replacement finishes with `KEY`, by the stand-in's record;
    - the next run uses `NEW_KEY`;
    - a paused hand-off approved after a replacement sends `NEW_KEY`;
    - after a removal, a paused hand-off to an agent that asks for a token gives an error result.
  - **Secret and callers**:
    - after the secret changes, the service starts and the agent is unreachable with `credential_unreadable`; entering the token again makes it usable;
    - a caller named later whose token equals the stored one gives `credential_is_callers`.
  - **Warnings and logs**: a remote `http` agent saved with a token logs the FR-019 warning. Adding, replacing, and removing log lines name the agent only.
  - **Other origins**: requests from another origin are refused on every route as before.
  - **`CONTRACT`** in `tests/test_agents_address_nowhere.py` gains the new codes.
- [X] T064 [P] [US3] Extend `web/__tests__/lib/agents.test.ts`, `web/__tests__/components/agents/agent-form.test.tsx`, and `web/__tests__/components/agents/agent-card.test.tsx` (FR-010, FR-011, FR-019, FR-022, R14).
  - **The form's field**:
    - is a password field with autocomplete off, empty when opened;
    - shows "Leave empty to keep the stored token" or "Enter the token again";
    - leaving it empty sends no `token`, and Remove token sends `null` after a confirmation that says an agent asking for a token cannot be used without one;
    - nothing typed is kept after sending or closing.
  - **Confirmations**:
    - the clear-text confirmation appears for `http` with a remote host and a token typed or kept, and not for `https` or a local host;
    - the move confirmation says "kept" for a path-only change and "discarded" for a change of scheme, host, or port without a new token.
  - **The card**:
    - "Token ends in 0001";
    - "Asks for a token";
    - "Token not used: the agent asks for no credential";
    - each new reason's sentence as text.

### Implementation for User Story 3

- [X] T065 [US3] Append migration 3 to `MIGRATIONS` in `src/freyja_agent/runtime/migrations.py`, as data-model.md gives it: `token_encrypted text`, `token_hint text`, `token_version integer NOT NULL DEFAULT 0`. Add its checksum to `RELEASED`.
- [X] T066 [US3] Add to `src/freyja_agent/delegates/agent_tokens.py` (R8):
  - `encrypt_token` and `decrypt_token` over `llm/secrets.py`'s `encrypt` and `decrypt`;
  - `TokenSecretMissing` and `TokenUnreadable`, with their own sentences, naming the token and `FREYJA_SECRET_KEY`.
- [X] T067 [US3] Extend `SavedAgentRecord`, the store protocol, and both stores in `src/freyja_agent/runtime/saved_agents.py`.
  - The record gains `token_encrypted`, `token_hint`, `token_version`, and `link_key`.
  - `add` and `change` take a token argument with three states: keep, set ciphertext and hint, remove.
  - A move of scheme, host, or port clears it unless one is given, in the same transaction (FR-011).
  - A token change alone moves `version` and the revision. SQL is composed with `sql` and marked.
- [X] T068 [US3] In `src/freyja_agent/delegates/agent_registry.py`:
  - key kept links by `link_key`;
  - decrypt a saved agent's token when a link is made, adding it to the `agents` group;
  - give a link that cannot decrypt the problem `credential_unreadable`, and one equal to a caller's `credential_is_callers`, each with no token.
- [X] T069 [US3] In `src/freyja_agent/api/schemas.py`:
  - `AgentCreate.token` (optional);
  - `AgentUpdate.token`, where left out keeps, a string replaces, and `null` removes. Both are `SecretStr`, with `TOKEN`'s rule and `hide_input_in_errors`.
- [X] T070 [US3] In `src/freyja_agent/api/agents.py`:
  - encrypt and pass the token to the store;
  - refuse with `secret_not_configured`, `token_not_allowed`, and `invalid`;
  - fill `token_hint` and `credential` for saved agents;
  - log the FR-027 lines and the FR-019 warning;
  - write the additions into `specs/005-web-delegate-agents/contracts/openapi.yaml`, marked "Added by feature 006".
- [X] T071 [P] [US3] In `web/lib/agents.ts`, `NewAgent.token?: string` and `AgentChange.token?: string | null`.
- [X] T072 [US3] In `web/components/agents/agent-form.tsx`, add:
  - the token field;
  - Remove token;
  - the clear-text confirmation;
  - the move confirmation's kept or discarded sentence (R14).
- [X] T073 [P] [US3] In `web/components/agents/agent-card.tsx`, show the token's hint, whether the agent asks for a token, "Token not used", and the reasons.
- [X] T074 [US3] Write `web/e2e/agents-token.spec.ts`, extending `web/e2e/api.ts` with agents that have tokens and the new sentences. Cover:
  - adding a remote agent with a token, through the clear-text confirmation;
  - the card's hint;
  - replacing the token;
  - removing it, with its confirmation;
  - a move's two confirmations;
  - a refused token's reason;
  - an unreadable token's form placeholder;
  - for User Story 1, an environment agent's card with its hint and no form;
  - for User Story 2, "Token not used" and the sentences of `credential_missing` and `auth_required` on a card;
  - for User Story 4, no text of the page holds a token beyond its hint after each of the above.

  Run it in Chromium and Firefox.
- [X] T075 [US3] Update `docs/agents.md` and `docs/web-console.md` for tokens in the console. Update `web/README.md`'s list of end-to-end specs.
- [X] T076 [US3] Run the whole suite, `pnpm test:coverage`, `pnpm test:e2e`, and the Postgres tests against `freyja_test_remote`, including `tests/integration/test_migrations_postgres.py`.
- [X] T077 [US3] Have an independent reviewer read the diff as the standing rules give it. Ask:
  - whether a stored token can be read back by any route, any move, or any sequence of changes;
  - whether a run in progress can see a new token;
  - whether the console can keep or show a typed token.
- [X] T078 [US3] Walk quickstart.md section 3 by hand on a check instance by the standing rules, and correct it where it differs. Time steps 2 and 3, from opening the form to the stand-in's record of the hand-off, and record the time in plan.md against SC-010's two minutes.
- [X] T079 [US3] Record in plan.md the names chosen and anything built differently.

**Checkpoint**: request 4. An operator adds, replaces, and removes a remote agent's token from the console. It is stored encrypted, belongs to its place, and reaches only the runs that start afterwards.

---

## Phase 6: User Story 4 - Tokens and remote addresses stay where they belong (Priority: P4)

**Plan phase 5, first half.**

**Goal**: the proofs run over everything every request opened, with both kinds of agent together.

**Independent Test**: quickstart.md section 4. `tests/test_agent_tokens_nowhere.py`, `tests/test_agents_address_nowhere.py`, `tests/test_thread_index_nowhere.py`, and `tests/test_telemetry_nowhere.py`.

- [X] T080 [P] [US4] Extend `tests/test_agent_tokens_nowhere.py` to drive every route of the Agents section with an environment agent and a saved agent, each with one of the two tokens, at the recognizable host. Include:
  - refusals, a check, a change of token, a removal, and a move;
  - runs that complete, pause, and fail;
  - an agent that refuses its token;
  - an agent that repeats its token in a reply, a progress update, and an error;
  - a console run;
  - a caller's thread (feature 009) with a caller token beside the agents'.

  Search every sink of T029 for both tokens beyond their hints, and for the caller token.
- [X] T081 [P] [US4] Extend `tests/test_agents_address_nowhere.py` with the same drive. Its last test (every route and refusal code driven by some part) passes with the new codes.
- [X] T082 [P] [US4] Extend `tests/test_thread_index_nowhere.py` and `tests/test_telemetry_nowhere.py` with a failed run whose error came from a refused token at the recognizable host.
- [X] T083 [US4] Run the four proofs at DEBUG and at INFO, and record in plan.md anything they found and how it was fixed.

**Checkpoint**: every user story is built and proven.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Plan phase 5, second half.**

- [X] T084 Walk the whole of quickstart.md on a check instance by the standing rules, in its order, and correct it where the built feature differs. Record in plan.md anything the walk found that no test covers.
- [X] T085 [P] Read the following against the code:
  - `README.md`, `docs/agents.md`, and `docs/web-console.md`;
  - `AGENTS.md`, `src/freyja_agent/AGENTS.md`, and `src/freyja_agent/delegates/AGENTS.md`;
  - `web/README.md`;
  - `.env.example`.

  They describe only what exists and name every file this feature added. Every setting is in `.env.example` and in the README's Configuration table.
- [X] T086 [P] Read `specs/003-a2a-agent-delegation/contracts/agent-config.md` and `specs/005-web-delegate-agents/contracts/openapi.yaml` against the routes, and contracts/agents-api.md against both.
- [X] T087 [P] Compare the two coverage numbers with T001's. Raise `fail_under` in `pyproject.toml` or a threshold in `web/vitest.config.mts` only with the owner's word.
- [X] T088 Run every gate once more on the finished branch:
  - the commit hook over all files (`uv run pre-commit run --all-files`, touching nothing while it runs);
  - `pnpm test:e2e` in both browsers;
  - the opt-in Postgres tests against `freyja_test_remote`;
  - Semgrep;
  - Trivy over the source;
  - the service's image built with `--network host` and scanned. In the image, check that `ssl.create_default_context()` loads the image's authorities.
- [X] T089 [P] Record in plan.md what was built differently from the plan, with the reason.
- [X] T090 Drop `freyja_test_remote` (`docker exec freyja-agent-postgres-1 dropdb -p 5434 -U freyja freyja_test_remote`) once the last request is merged.
- [X] T091 Write the release note the plan's Rollout asks for, in the request's description:
  - every instance runs this version before the first remote agent or token is saved;
  - every `https` agent is verified against the machine's trust store.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies.
- **Foundational (Phase 2)**: depends on Phase 1. It blocks every story.
- **User Story 1 (Phase 3)**: depends on Phase 2. It is the MVP.
- **User Story 2 (Phase 4)**: depends on Phase 3: a refusal needs a token to refuse.
- **User Story 3 (Phase 5)**: depends on Phase 4. Its console shows the reasons of Phase 4, and its tokens use the groups, the interceptor, and the cleaning of Phase 3.
- **User Story 4 (Phase 6)**: depends on Phase 5. The proofs grow in every phase before it, and this one runs them over everything.
- **Polish (Phase 7)**: depends on all.

The requests are merged in order, each before the next branch is made from `main`, since requests are squash-merged and their branches deleted.

### Within Each Phase

- Tests come first, and fail before the implementation starts.
- `src/freyja_agent/config.py` is changed in T010, T011, T012, and T033. `delegates/a2a_agents.py` in T014, T018, T037, T040, and T052. `delegates/agent_registry.py` in T015, T017, T039, T055, and T068. `delegates/addresses.py` in T016, T017, and T038. `delegates/agent_cards.py` in T018, T036, T040, and T051. `api/agents.py` in T011, T041, and T070. `api/schemas.py` in T041, T056, and T069.
- `tests/test_agent_hosts.py` grows in T003, T004, and T026; `tests/test_agent_credentials.py` in T027 and T028; `tests/test_agent_tokens_nowhere.py` in T029, T050, and T080; `tests/test_agents_address_nowhere.py` in T009, T050, T056, T063, and T081.
- Phase 2: T011 follows T010; T012 follows T011; T014 follows T013; T017 follows T016; T018 follows T016.
- Phase 3: T034 before T028's run; T036 before T037; T038 before T039 and T040.
- Phase 4: T051 before T052 to T055.
- Phase 5: T065 before T067; T066 before T068 and T070; T067 before T068 and T070; T074 follows T072 and T073.

### Parallel Opportunities

- Phase 1: T002 beside T001.
- Phase 2: T003 to T009 together; T013 beside T010 to T012; T019 beside T020, and T021 after both.
- Phase 3: T025 to T032 together; T034, T035, and T042 beside T033.
- Phase 4: T048, T049, and T050 together.
- Phase 5: T061 to T064 together; T071 and T073 beside T065 to T070.
- Phase 6: T080, T081, and T082 together.
- Phase 7: T085, T086, T087, and T089 together.

---

## Parallel Example: Phase 2

```text
# The tests, each in a file of its own or a part of one no other task touches:
T003, T004  tests/test_agent_hosts.py
T005, T006  tests/test_agent_transport.py
T007        tests/test_agents_api.py, tests/test_saved_agent_store.py, tests/test_agents_startup.py
T008        tests/test_addresses.py
T009        tests/nowhere.py and the three proofs

# Then the module that depends on nothing new, beside the settings:
T013 src/freyja_agent/delegates/agent_transport.py
T010 src/freyja_agent/config.py
```

## Parallel Example: Phase 5

```text
T061 tests/test_migrations.py, tests/integration/test_migrations_postgres.py
T062 tests/test_saved_agent_store.py, tests/integration/test_saved_agents_postgres.py
T063 tests/test_agent_tokens_api.py
T064 web/__tests__/lib/agents.test.ts, web/__tests__/components/agents/*.test.tsx
```

---

## Implementation Strategy

### MVP First (requests 1 and 2)

1. Phase 1 and Phase 2: remote addresses, the connection's check, trust, and host removal. Merge as request 1.
2. Phase 3: environment agents' tokens, sent only when asked and only to their agent, and cleaned from everything. Merge as request 2.
3. **Stop and validate**: quickstart sections 1 and 2 (steps 2 to 4). A deployment configured through the environment can now use agents on other hosts.

### Incremental Delivery

- Request 3 adds the refusals, request 4 the console, and request 5 the full proofs and the documents.
- Each request is usable alone, and none leaves a path open that the next one closes. The check, host removal, token cleaning, and the proofs of each come in the same request as what they protect.

## Phase 8: Convergence

- [X] T092 Treat `_` as a host character in `src/freyja_agent/delegates/addresses.py` (`_HOST`, `_HOST_AND_PORT`, and the bare-host boundaries), since `HOST_NAME` accepts it in an agent host, so that an address or a remote host with an underscore is removed like any other; add such a host to `tests/test_addresses.py` and to the address proof per FR-023 (partial)
- [X] T093 List a saved agent whose token was removed, and whose card asked for a bearer token at its last reading, as unreachable with `credential_missing` at once, without contacting it, in `src/freyja_agent/delegates/agent_registry.py` and `src/freyja_agent/api/agents.py`, with a test of the listed state, the warning, and `unusable` per US3-AC7 (partial)
- [X] T094 Add a token received by the Agents routes to the agents' group of `TOKENS` only once it is stored, not before a refusal, in `src/freyja_agent/api/agents.py`, with a test that refused requests add nothing per plan: Performance Goals and research R11 (contradicts)
- [X] T095 Accept only ASCII digits for an agent host's port, refuse brackets around anything but an IPv6 address, and give `_AGENT_HOSTS_RULE` for every refused entry in `src/freyja_agent/config.py`, with tests in `tests/test_agent_hosts.py` per FR-001 (partial)
- [X] T096 Give a saved agent's withheld token as the reason before `auth_required` in `AgentLink._card_and_client` (`src/freyja_agent/delegates/a2a_agents.py`), with a test per FR-009 and research R8 (partial)
- [X] T097 Correct the `FREYJA_A2A_AGENTS` comment in `.env.example`, and in `docs/agents.md` the sentence on moving a saved agent and the one giving `card_needs_credential` and `certificate` for agents elsewhere only, per FR-001 and plan: documents (partial)
- [ ] T098 Bring FR-028 and SC-002 into line with FR-017's refusal of an undeclared credential by a local agent (plan, Request 3, item 9), as a spec change the owner decides per FR-028 (contradicts)
- [ ] T099 Run the approval and mode tests for the subagent, a background run, a console run, and a caller's thread with a remote agent beside a local one, or record that SC-008 holds by construction, per SC-008 (partial)
- [ ] T100 Limit `keep_name`'s exception to the text the service words itself, or bring FR-023 into line with it (plan, Request 1, item 3), per FR-023 (partial)
- [ ] T101 Stop a call under way from presenting the token once a reading finds the card asks for none, or record a spec change that accepts it (plan, Request 2, review finding 4), per FR-013 and FR-015 (contradicts)

## Phase 9: Convergence

- [X] T102 CRITICAL: Remove the token being stored from a card's details before they are saved, on an add and on a move that gives a token, without adding a token that is refused to `TOKENS`, in `src/freyja_agent/api/agents.py`; have the token proof search the saved agents' stored card details and a saved agent's list entry while it is not in use, per Constitution IV, FR-020, FR-021 (contradicts)
- [X] T103 Log the FR-027 warning naming the agent alone when a removed token leaves a saved agent unusable, and assert it in T093's test, per FR-027 (partial)

## Phase 10: Convergence

- [X] T104 CRITICAL: On a move that keeps the stored token (the path alone changes and no token is given), clean the details of the card read at the new address of that token too, decrypted for the purpose, so an instance that has not yet made the agent's link does not store it in clear, in `src/freyja_agent/api/agents.py`, with a test of such a move on an instance that has not seen the token, per Constitution IV, FR-020, FR-021 (partial)
- [X] T105 Note in plan.md that an address glued to a longer name by an underscore is now kept as another name, as one glued by a hyphen was, per FR-023 (partial)
- [ ] T106 Add a saved agent that is not in use, whose card repeats its token, to the token proof, per T102 (partial)

## Phase 11: Convergence

- [X] T107 CRITICAL: On a change that gives a token without a move, clean the card details already stored of that token and write them back, in `src/freyja_agent/api/agents.py`, with a test that the store and a fresh instance's listing of the agent hold no token, per Constitution IV, FR-020, FR-021 (contradicts)
- [X] T108 On every move, clean the new card's details of the stored token too, whether the move keeps, discards, removes, or replaces it, on an instance that has not made the agent's link, in `src/freyja_agent/api/agents.py`, with tests of a move that removes and one that replaces the token, per FR-020, FR-021 (partial)

## Phase 12: Convergence

- [X] T109 CRITICAL: Match a check's write of card details, and the cleaning a token change writes back, to the agent's `link_key`, so neither is kept once the token changed since it began, in `src/freyja_agent/runtime/saved_agents.py` (both stores) and `src/freyja_agent/api/agents.py`, with a test that races a check against a token change, per Constitution IV, FR-020, FR-021 (contradicts)
- [X] T110 After cleaning a text that was cut before cleaning, drop what a cleaning may have pulled into the kept part, in `card_details` (`src/freyja_agent/delegates/agent_cards.py`), with a test of a card that repeats a 4,096-character token, per FR-021 (partial)
- [X] T111 At start, clean the kept card details of every saved agent with a readable stored token of that token, for an agent not in use too, in `src/freyja_agent/delegates/agent_registry.py`, with a test, per Constitution IV, FR-020 (partial)

## Phase 13: Convergence

- [X] T112 CRITICAL: In `_clean_kept_card`, clean the agent's current card details of the request's token, read again, and write them under its current `link_key`, again when the write is refused, so overlapping changes of the token leave neither token kept, in `src/freyja_agent/api/agents.py`, with a test of two overlapping changes, per Constitution IV, FR-020 (contradicts)
- [X] T113 Say that a check keeps nothing when the agent was moved or removed, or its token changed, in `specs/005-web-delegate-agents/contracts/openapi.yaml`, `docs/agents.md`, `web/components/agents/check-result.tsx` with its test, and the check's log line in `src/freyja_agent/api/agents.py`, per the 005 contract (partial)

## Phase 14: Convergence

- [X] T114 CRITICAL: Write card details only when the kept ones are still those that were read (`expected`), in `replace_card` of both stores (`src/freyja_agent/runtime/saved_agents.py`, under the row's lock in Postgres), and pass it from `_clean_kept_card` and the check in `src/freyja_agent/api/agents.py`, so that no write puts back a token another one cleaned, with a test of the interleaving that kept the current token, per Constitution IV, FR-020 (contradicts)
- [X] T115 Record in plan.md that FR-021 covers the agent's token as it is: a token replaced, which an instance never held, is cleaned where it is known and not after a restart; correct T112's "neither token" there, per FR-021 (partial)
- [X] T116 Say that a check keeps nothing when the token changed in the comments on `recorded` in `src/freyja_agent/api/schemas.py` and `web/lib/agents.ts`, per T113 (partial)

## Phase 15: Convergence

- [X] T117 Answer `recorded` when the kept details already equal those written, before comparing `expected`, in both stores; compare `link_key` in the check's `_still_there`; and say that a check keeps nothing when the agent's details were replaced meanwhile too, in the 005 contract, `docs/agents.md`, `web/components/agents/check-result.tsx` with its test, and the comments on `recorded`, with tests, per the 005 contract (partial)
- [X] T118 Pass `expected` from the start's cleaning of kept details in `src/freyja_agent/delegates/agent_registry.py`, per T114 (partial)
- [X] T119 Say "the agent's token as it is" in `_clean_kept_card`'s docstring, and record with T115's limit that an instance that cannot read the stored token cannot clean it either, per FR-021 (partial)

## Phase 16: Convergence

- [X] T120 Compare the kept card details too in the check's `_still_there` (`src/freyja_agent/api/agents.py`), so a check that writes nothing says nothing was kept when another write replaced them meanwhile, with a test; reword the comment on `CardRecorded.recorded` and the name of the console's test, per the 005 contract and T117 (partial)
