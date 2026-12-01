# Implementation Plan: Delegate Agents on Other Machines, with a Credential

**Branch**: `006-remote-agent-credentials` | **Date**: 2026-11-30 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/006-remote-agent-credentials/spec.md`, as read again against features 005 and 007 to 011 on 2026-11-30.

## Summary

Let Freyja hand work to an agent that runs elsewhere, and present it a bearer token. A deployment names the places agents may be, as `host:port` entries of a new setting, `FREYJA_A2A_AGENT_HOSTS`. An address is accepted when it is on this machine, as today, or at one of those places, for environment agents and saved agents alike. Nothing is looked up to decide.

**Every connection is checked.** Each time the service connects to a remote agent, the address the name resolves to is checked, and the connection goes to that checked address. A loopback, unspecified, or link-local destination is refused. This is done by a network backend under httpx's connection pool. Every agent's TLS is verified against the machine's trust store, no longer certifi's.

**The token.** An agent may have one token:
- an environment agent's is a new `token` field of its entry in `FREYJA_A2A_AGENTS`;
- a saved agent's is entered in the Agents section and stored Fernet-encrypted under `FREYJA_SECRET_KEY`, with the helpers feature 004 uses for model keys.

**When it is sent.** The card is read without the token. What the card asks for is computed from its requirements and every skill's: no credential, a bearer token, or another kind. Only when it asks for a bearer token does the SDK client get an interceptor that adds `Authorization: Bearer` to every call it makes: message, answer, task read, cancel.
- Interfaces stay pinned to the configured scheme, host, and port.
- Redirects are not followed.
- A request hook refuses a token on any other origin.

**A refused token.** It is recognized from the cause chain of the error, and given a fixed reason of the service's own words. It marks the agent unreachable and turns the hand-off into an error result. It also stops the worker from reading that agent's tasks until the token changes, a message is accepted, or the service restarts.

**A token belongs to its place.** A move to another scheme, host, or port clears it in the same transaction, unless a new one is given. A token change moves a token version that is part of the link's key and not of the task's ref. So runs that start afterwards use the new token, a run in progress keeps its own, and no task is given up.

**Nothing leaks.** No token appears beyond its last four characters:
- 009's token scrubber gains a group for agents' tokens;
- replies, progress, reasons, error results, the list of threads, a console run's events, and every log record are cleaned of it;
- progress is cleaned before it is cut.

A remote host by itself is removed from text the service words, from log records, and from libraries' lines. It is left where an agent wrote it, and, by the owner's answer, in a console run's text other than whole addresses.

Approval does not change. The agent's own mode and the switch decide, as for a local agent.

Design details are in [research.md](research.md), the entities and the migration in [data-model.md](data-model.md), the settings and the API in [contracts/](contracts/), and the manual walk-through in [quickstart.md](quickstart.md).

## Technical Context

**Language/Version**: Python 3.12 for the service (`.python-version`), managed by uv with the committed `uv.lock`, src layout. TypeScript on Node with pnpm for the web app (`web/pnpm-lock.yaml`).

**Primary Dependencies**: no package is added on either side.
- The service uses a2a-sdk 1.3.0 (its `ClientCallInterceptor`), httpx 0.28.1 and httpcore 1.0.9 (`AsyncConnectionPool` with a `network_backend`), anyio 4.15.1 (`getaddrinfo`), the standard library's `ssl`, and the existing Fernet helpers over `cryptography` 50.0.2.
- The web app is Next.js 16 with the App Router, React 19, Tailwind CSS 4, shadcn/ui, and swr, as it is.

**Storage**: the existing Postgres database.
- Migration 3 adds three columns to `freyja_agents`: `token_encrypted` (nullable), `token_hint` (nullable), and `token_version` (default 0). It changes nothing else, so an older build works on the newer schema.
- A remote destination is stored in the existing UNIQUE `destination` column, in a form that cannot equal a local one.
- The in-memory saved-agent store gains the same fields.

**Testing**: pytest with pytest-asyncio, the scripted chat model, in-memory persistence, and the stand-in agent in process, as before.
- The stand-in gains a required token, a record of each request's `Authorization` header, a redirect on its RPC route, a card that points elsewhere, and an answer that repeats its token.
- The check of where a connection leads is tested with a resolver and an inner backend of the test's own.
- Trust is tested with two TLS listeners on loopback whose authority the test makes with `cryptography`.
- The Postgres tests cover migration 3 and the store's token transitions.
- The web app uses Vitest, and Playwright in Chromium and Firefox with the service's answers handed to the page.
- No network, no agent installed or running.

**Target Platform**: a Linux server process (uvicorn), one or more instances sharing one database. Agents may now be on other hosts the deployment names. A current desktop browser for the console.

**Project Type**: web application. The service is in `src/freyja_agent/` and the web app in `web/`.

**Performance Goals**:
- One more name resolution per new connection to a remote agent. Connections are pooled per link.
- One Fernet decryption per saved agent with a token, when its link is made, not per request.
- No added request per run.
- The scrubber's work grows with the number of tokens and remote hosts. Both are bounded: at most 20 saved agents beside the environment's.

**Constraints**:
- No token on a card request, at another origin, or to an agent whose card asks for none (SC-004).
- No connection to a loopback, unspecified, or link-local destination for a remote agent (SC-014).
- No verification switched off (FR-018).
- No token beyond four characters, and no remote host outside the Agents routes' `url`, in anything returned, streamed, kept, sent to a collector, or logged (SC-005, SC-006).
- A run in progress keeps its token (FR-010).
- No blocking I/O in async code: name resolution goes through `anyio.getaddrinfo` (Ruff `ASYNC`).
- SQL through psycopg's `sql` module with the Semgrep mark.
- The web app holds no credential and calls no agent (principle III).

**Scale/Scope**:
- At most 50 agent hosts and 20 saved agents.
- One new setting and one new field of an existing one.
- Three columns.
- Two new fields in an agent's answer, one new field in each change request, two new refusal codes, and ten new reasons.
- Two new modules in the service (`delegates/agent_transport.py`, `delegates/agent_tokens.py`) and one new Playwright spec.

Out of scope per the spec: authentication of Freyja's own API, other kinds of credential, added certificate authorities, proxies, patterns of hosts, and DNS rebinding of the service's API.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

Checked against constitution 1.6.0, before research and again after design.

| Principle | Touched? | How the plan satisfies it | Pre-research | Post-design |
|---|---|---|---|---|
| I. Human approval for environment-changing actions | Yes, kept as it is | No tool is added and no classification changes. Whether a message to an agent pauses is decided by the agent's own mode and the switch, generated into the gate from the catalog at every build (005 FR-022 as amended by 010 FR-003), for a remote agent as for a local one (FR-024). A token, a host, and a card's credential never reach the gate (R5). An operator's change of a token is a request to the API behind `refuse_other_origins`, like any change of an agent. A refused token turns a call into an error result. It never sends anything a person did not decide, and never sends twice (R10). | PASS | PASS |
| II. Protocol-based delegation | Yes | Agents are still reached over A2A through the SDK's client. The token goes through the SDK's own per-call hook, an interceptor (R6). Bearer authentication is what the A2A card declares. No agent framework is imported. | PASS | PASS |
| III. One runtime, every environment | Yes | One transport rule for every environment. The agent hosts and tokens come from configuration, and an empty list is the safe local default. `build_agent` stays the only assembly point, and the stand-in plays every agent in the tests. The console only shows what the API returns and asks the operator to confirm. Its one check of its own, whether a token would go in clear, decides whether to ask and nothing else, and the service applies the same rule without it (R14). | PASS | PASS |
| IV. Configuration through settings | Yes, central | **Deployment configuration**: `FREYJA_A2A_AGENT_HOSTS` and an environment agent's token are read through `Settings`, documented in `.env.example`, and empty by default, which is the behavior before the feature (FR-001, FR-003). The list is deployment configuration because it bounds what the unauthenticated API can point the service at (spec, Assumptions). **Operator-managed configuration**: a saved agent's token is kept in the database, changed only through the API, encrypted under `FREYJA_SECRET_KEY`, never returned beyond four characters, never logged, and never written to a thread (R8, R11). Environment agents stay valid as read-only defaults. Nothing is hardcoded; the test hosts and tokens are in the tests only. | PASS | PASS |
| V. Automated quality gates | Yes | Every FR has a test (map below). The default suites need no network, database, or agent. Name resolution is async, and SQL is composed with `sql` and marked for Semgrep. No dependency is added, so the lock files Trivy reads do not change. The tests' tokens are values `.gitleaks.toml` already lets through, by exact value (R16). pyright reports nothing: the one private attribute set, httpx's `_pool`, is reported by no rule in `standard` mode, and a test pins it (R3). No new Ruff suppression is planned. Each phase keeps both coverage floors; the store's Postgres code is measured as CI runs the suite, with the Postgres tests. | PASS | PASS |
| VI. Deterministic guardrails before model judgment | Yes, central | Each of these is a fixed rule on configured or stored values, run before any request and independent of a model: whether an address is accepted, whether a connection may go where a name leads, what a card asks for, whether a token is sent and where, whether a token equals a caller's, and whether a refused agent is read again (R2, R3, R5, R6, R9, R10). | PASS | PASS |
| Technology constraints | Yes | Python 3.12, uv, src layout, Deep Agents over LangGraph, FastAPI, Ruff, pyright at its pinned version. The web app stays Next.js with TypeScript, pnpm, Biome, and Vitest. | PASS | PASS |

No deviation. Three additions carry complexity and are justified here:

- **A network backend under httpx's pool** (R3). FR-005a asks for a check at each connection that the connection then honors. The network backend is the one place where the address dialled is known and TLS still checks the name. The subclass sets httpx's `_pool`, and a test fails if httpx stops using it.
- **A link key apart from the task ref** (R7). A token change must reach the next runs and not a run in progress, and must give up no task. One ref cannot do both.
- **Groups in the token scrubber, and bare-host removal with a protected name** (R11, R12). One scrubber keeps one place to search. The groups stop callers and agents erasing each other's tokens. Bare-host removal is a separate method, so that the places the owner and FR-023 exclude keep the old behavior.

## Project Structure

### Documentation (this feature)

```text
specs/006-remote-agent-credentials/
├── spec.md              # from /speckit-specify, clarified, read again 2026-11-30
├── plan.md              # This file
├── research.md          # Phase 0: decisions R1 to R18, what is not verified, what is not covered
├── data-model.md        # Phase 1: settings, columns, link fields, reasons, transitions
├── quickstart.md        # Phase 1: manual validation, one section per user story
├── contracts/
│   ├── README.md        # what is where
│   ├── settings.md      # FREYJA_A2A_AGENT_HOSTS and an entry's token
│   └── agents-api.md    # the Agents routes' changes, refusals, and reasons
├── checklists/
│   └── requirements.md  # from /speckit-specify
└── tasks.md             # from /speckit-tasks (not created by /speckit-plan)
```

### Source Code (repository root)

```text
src/freyja_agent/
├── config.py                  # + a2a_agent_hosts and its validator (R1); canonical_address and
│                              #   destination take the agent hosts (R2); A2aAgentConfig gains
│                              #   token; Settings checks each environment agent's address,
│                              #   user name, and token against the hosts and the callers (R2, R9)
├── delegates/
│   ├── agent_transport.py     # NEW: CheckedBackend and ForbiddenDestination; CheckedTransport
│   │                          #   with the checked pool; the machine's TLS context (R3, R4)
│   ├── agent_tokens.py        # NEW: the token rule, the hint, encrypt and decrypt with the
│   │                          #   agents' own errors and sentences, the comparison with
│   │                          #   callers' tokens (R8, R9)
│   ├── agent_cards.py         # card_credential (R5); card_code without the blanket refusal;
│   │                          #   the new codes and sentences; failure_code over a cause
│   │                          #   chain (R10)
│   ├── a2a_agents.py          # AgentLink gains token, credential, problem, refused; the
│   │                          #   BearerToken interceptor and the origin hook (R6);
│   │                          #   default_transport picks CheckedTransport for a remote
│   │                          #   address; describe cleans tokens and bare hosts; progress
│   │                          #   cleaned before the cut; _poll stops at a refusal (R10, R11)
│   ├── a2a_tools.py           # replies and outcomes cleaned of tokens; a refusal on a
│   │                          #   hand-off, answer, or cancel is its own error result (R10)
│   ├── agent_registry.py      # links keyed by link_key; tokens decrypted into links and given
│   │                          #   to the scrubber; host_not_allowed as a reason not to be in
│   │                          #   use; the warnings of FR-019 and FR-027 (R2, R7, R8)
│   ├── delegation_worker.py   # reads no task of a refused link; a refusal on a check marks it
│   │                          #   (R10)
│   └── addresses.py           # TokenScrubber groups; remote hosts and scrub_hosts; the record
│                              #   factory cleans both groups and bare hosts, never an agent's
│                              #   name (R11, R12)
├── runtime/
│   ├── migrations.py          # + migration 3 (data-model)
│   ├── saved_agents.py        # the token fields, link_key, and the transitions: enter,
│   │                          #   replace, remove, discard on a move (R7)
│   ├── callers.py             # TOKENS.set("callers", ...)
│   └── unattended.py          # a console run's events cleaned of tokens as well (R11)
└── api/
    ├── agents.py              # token on add and change; secret_not_configured and
    │                          #   token_not_allowed; token_hint and credential in answers; the
    │                          #   log lines of FR-027 (R13)
    ├── schemas.py             # AgentCreate.token, AgentUpdate.token (keep, replace, null
    │                          #   removes), Agent.token_hint, Agent.credential, the new reasons
    └── thread_index.py        # a run's error cleaned of tokens when read, as of addresses

tests/
├── a2a_stub.py                        # required token, header record, RPC redirect, a card
│                                      #   that points elsewhere, an answer with the token,
│                                      #   --host and --token as a process (R15)
├── conftest.py                        # make_a2a_app with agent hosts and tokens
├── nowhere.py                         # + no_host
├── test_agent_hosts.py                # NEW: the setting, its refusals, canonical_address and
│                                      #   destination for remote addresses, environment
│                                      #   entries at startup (FR-001 to FR-005, FR-007)
├── test_agent_transport.py            # NEW: CheckedBackend on every forbidden form, at every
│                                      #   connection; the pool in use; trust with a made-up
│                                      #   authority (FR-005a, FR-018)
├── test_agent_credentials.py          # NEW: card_credential over every shape; who is sent the
│                                      #   token, where, and on which requests; redirects;
│                                      #   cards that point elsewhere (FR-012 to FR-015)
├── test_agent_refusals.py             # NEW: each reason; error results; the worker stops and
│                                      #   starts again; no repeat of a refused request
│                                      #   (FR-016, FR-017)
├── test_agent_tokens_api.py           # NEW: add, replace, remove, move, secret missing or
│                                      #   changed, a caller's token, stale versions, runs in
│                                      #   progress and paused (FR-008 to FR-011, FR-019)
├── test_agent_tokens_nowhere.py       # NEW: two recognizable tokens searched for everywhere
│                                      #   (FR-020, FR-021, SC-005)
├── test_agents_address_nowhere.py     # + a remote host, the new refusals in CONTRACT (FR-023)
├── test_thread_index_nowhere.py       # + a token and a remote host
├── test_telemetry_nowhere.py          # + a token and a remote host
├── test_addresses.py                  # + scrub_hosts, the protected name, token groups
├── test_saved_agent_store.py          # + the token transitions
├── test_agent_cards.py                # CHANGED: auth_required's sentence; a card that declares
│                                      #   and does not require is usable
├── test_migrations.py                 # + RELEASED[3]
└── integration/
    ├── test_migrations_postgres.py    # applies migration 3
    └── test_saved_agents_postgres.py  # + the token transitions, under two pools

web/
├── lib/agents.ts              # token in NewAgent and AgentChange (null removes); token_hint
│                              #   and credential in Agent; the new reasons
├── components/agents/
│   ├── agent-form.tsx         # the token field; Remove token; the clear-text confirmation;
│   │                          #   the move confirmation says kept or discarded (R14)
│   └── agent-card.tsx         # Token ends in XXXX; asks for a token; token not used
├── __tests__/lib/agents.test.ts, __tests__/components/agents/agent-form.test.tsx,
│   agent-card.test.tsx        # + the above
└── e2e/
    ├── api.ts                 # + agents with tokens; the new sentences; auth_required's new one
    └── agents-token.spec.ts   # NEW: User Story 3's console part
```

Also edited:
- `.env.example`: `FREYJA_A2A_AGENT_HOSTS`, and `token` in the `FREYJA_A2A_AGENTS` example.
- `README.md` and `docs/agents.md`: remote agents and tokens. `docs/agents.md` stops saying agents are loopback-only.
- `src/freyja_agent/AGENTS.md`: the new setting.
- `src/freyja_agent/delegates/AGENTS.md`: the two new modules.
- `specs/003-a2a-agent-delegation/contracts/agent-config.md`: the token field and the address rule.
- `specs/005-web-delegate-agents/contracts/openapi.yaml`: the additions of [contracts/agents-api.md](contracts/agents-api.md), marked "Added by feature 006", in the phase that builds them.

**Structure Decision**: the two existing projects, each in its place.
- **`delegates/`**: what reaches an agent stays here. The transport and the tokens get modules of their own, so `a2a_agents.py`, already the largest module there, gains only what the link holds.
- **`runtime/`**: the token columns live with the saved agents' store.
- **`api/`**: only the routes' fields change.

### Phases

Each phase is one pull request and leaves the suite passing and the README and `docs/` true. With no agent host and no token configured, the service after any phase is what it was before the feature, apart from what FR-028 lists.

| Phase | What it builds | Stories | Shown working by |
|---|---|---|---|
| 1 | Where an agent may be, and the connection: `FREYJA_A2A_AGENT_HOSTS`; remote addresses for environment and saved agents, their destination, and `host_not_allowed`; `CheckedBackend` and the machine's trust for every agent; bare-host removal (FR-023), so that no remote host leaks from the first phase that accepts one; the proofs of a remote host in the address, thread-index, and telemetry tests. No token yet: a card that asks for one is refused, as before. | 1 (without the token), and the host part of 4 | A start with agent hosts set, and the refusals of a host not listed, by hand (the stand-in's `--host` arrives in phase 2); `test_agent_hosts.py`, `test_agent_transport.py` |
| 2 | Environment agents' tokens and when a token is sent: the entry's `token` and its rules, the comparison with callers' tokens; `card_credential`; the interceptor and the origin hook; the scrubber's agents' group, with replies, progress (before the cut), reasons, console runs, and the list of threads cleaned; the warning of FR-019 for an environment agent; the new proof of no token. | 1, and 2 apart from refusals | Sections 1 and 2.2, 2.3; `test_agent_credentials.py`, `test_agent_tokens_nowhere.py` |
| 3 | Refusals: `failure_code` and every new reason; error results; the link's `refused` and the worker; the log lines of FR-027. | 2 | Section 2.1; `test_agent_refusals.py` |
| 4 | Saved agents' tokens: migration 3, the store's transitions, the routes and their refusals, the 005 contract's additions, the console's form, card, and confirmations, and the end-to-end spec. | 3 | Section 3; `test_agent_tokens_api.py`, `web/e2e/agents-token.spec.ts` |
| 5 | The quickstart walked by hand and corrected; the proofs run over every route and sink with both kinds of agent; `README.md`, `docs/agents.md`, the `AGENTS.md` files, and the 003 contract read against the code. | 4, and all | Every section of the quickstart |

Why this order:
- **Phase 1 first.** The connection's check and bare-host removal come in the first phase that accepts a remote address, so no phase can reach a forbidden destination or leak a host.
- **Phase 2.** The token comes only once it can be sent nowhere but its agent, and cleaned from everything.
- **Phase 3.** Refusals follow because they need a token to refuse. Until phase 3, a refusal is reported as feature 005 reports any failure, through `describe`, which already cleans the token from phase 2.
- **Phase 4.** Saved tokens come last among the builds. They need the secret, the store, the routes, and the console together, and environment agents already show the whole path.

### Requirement to test map

| Requirement | Tests |
|---|---|
| FR-001, FR-003 | `test_agent_hosts.py` (each refusal names the setting, not the entry; empty list changes nothing) |
| FR-002, FR-004, FR-005 | `test_agent_hosts.py`, `test_agents_api.py` (a saved agent refused at add and move; not in use after a restart, its tasks given up, only removal allowed), `test_saved_agent_store.py` (destinations) |
| FR-005a | `test_agent_transport.py` (every form, every connection, a name that changes), `test_agent_refusals.py` (`host_forbidden`) |
| FR-006, FR-007 | `test_agent_hosts.py` (environment entries), `test_agent_tokens_api.py` (saved), with a caller's token for both |
| FR-008, FR-009, FR-010, FR-011 | `test_agent_tokens_api.py`, `test_saved_agent_store.py`, `integration/test_saved_agents_postgres.py`; `web/__tests__/components/agents/agent-form.test.tsx`; `web/e2e/agents-token.spec.ts` |
| FR-012, FR-013, FR-014, FR-015 | `test_agent_credentials.py` (the stand-in's own record of headers on every request kind; card requests; other origins; redirects) |
| FR-016, FR-017 | `test_agent_refusals.py`, `test_agent_cards.py` |
| FR-018 | `test_agent_transport.py` (the made-up authority) |
| FR-019 | `test_agent_tokens_api.py` (the warning), `agent-form.test.tsx` and `agents-token.spec.ts` (the confirmation) |
| FR-020, FR-021 | `test_agent_tokens_nowhere.py`, `test_thread_index_nowhere.py`, `test_telemetry_nowhere.py`, `test_addresses.py` (groups; the cut) |
| FR-022 | `agent-card.test.tsx`, `agent-form.test.tsx`, `agents-token.spec.ts` |
| FR-023 | `test_agents_address_nowhere.py`, `test_addresses.py` (whole names, the protected name, console runs) |
| FR-024 | `test_agents_approval.py` and `test_agents_mode.py`, run with a remote agent beside a local one |
| FR-025 | `test_agent_credentials.py` (an add, a change, a check read the card only; no proxy) |
| FR-026 | `test_threads_other_origins.py` and `test_agents_api.py` (unchanged routes, new fields) |
| FR-027 | `test_agent_tokens_api.py`, `test_agent_refusals.py` (log lines) |
| FR-028 | the existing suite, changed only as research R18 lists |
| FR-029 | all of the above; `agents-token.spec.ts` for the console's part of every user story: an environment agent's card (User Story 1), the token's indications and the reasons (User Story 2), the form and its confirmations (User Story 3), and no token beyond its hint on the page (User Story 4) |

## Complexity Tracking

None. The Constitution Check passed without deviations before research and after design. The three additions that carry complexity are justified under the Constitution Check above.

## Rollout

- **Every instance first.** Every instance runs this version before the first remote agent or token is saved (spec, Assumptions).
- **An older build.** It ignores the new columns. A saved agent with a token is, on that build, an agent whose card asks for a credential it cannot present, so it is not used, and no message reaches it. A saved remote agent is worse: that build makes each saved agent's link with `A2aAgentConfig(url=record.url)` (`agent_registry.py:280-288`), whose validator refuses a remote address. So that build's set of agents, and with it its runs, would fail. This is why the spec requires every instance to run this version first, and the release notes repeat it. This is reasoned from the code on `main` and is not tested.
- **Trust.** Every agent over `https` is verified against the machine's trust store from phase 1, no longer certifi's bundle. An agent whose certificate only certifi trusts stops being reachable, with the reason `certificate`. The release notes say so; the service's image carries the usual public authorities.
- **Going back.** Going back to an earlier build leaves the columns and the stored tokens in place, unused.

## Corrections to the spec made with this plan

Two statements of the spec are brought in line in the same request:

- **FR-016's list of reasons** gains "the agent's host name could not be resolved". User Story 4, scenario 5, asks that a failure to reach a remote agent, such as a name that cannot be resolved, be reported in the service's own words with its kind. That needs a reason of its own (R10).
- **SC-012** says the service presents a refused token "zero more times" until one of FR-017's events. The flag that holds it is per instance, as the worker is, so another instance that never met the refusal presents the token once, as an instance just started does. SC-012 now says that the instance that met the refusal presents the token zero more times, and that another instance that has not met it presents it at most once. Storing the flag would need a row for environment agents, which have none (R10).

## Analysis (2026-11-30)

`/speckit-analyze` cross-checked the spec, this plan, and the tasks. A reader that had written none of them made the check.
- **Result**: 44 requirements, all covered by at least one task, and 91 tasks. No finding against the constitution.
- **Findings**: 2 high, 5 medium, and 13 low.
- **Resolution**: each was resolved in the documents, in the tasks' pull request, apart from F17, which needs no change. None was asked of the owner.

| # | Severity | Finding | Resolution |
|---|---|---|---|
| F1 | High | User Story 3, scenario 13, said a move without a token leaves the agent with none at its new address. A move reads the new card and refuses an agent that cannot be used, so when that card asks for a bearer token, the move is refused. The quickstart expected the opposite. | FR-011 and the scenario say the move is refused there. The contract, T063, and quickstart section 3 say so too. |
| F2 | Medium | Quickstart section 3 moved the agent to a port where nothing listened. | A second stand-in on that port, and a step that moves with the token typed. |
| F3 | High | FR-029 asks for an end-to-end test of the console's part of every user story. The map and T074 covered User Story 3 only. | T074 and the map cover all four stories' console parts. |
| F4 | Medium | Request 2 sends environment agents' tokens over remote `http`, but the warning of FR-019 came only in request 3. | The warning moves to request 2 (T039, tested in T028). Phase 2's and 3's rows say so. |
| F5 | Medium | `AgentTransport` is already a type alias in `a2a_agents.py:73`. | The new class is `CheckedTransport` in research R3, this plan, and the tasks. |
| F6 | Medium | The tasks' table gave request 4 as T061 to T083. | T061 to T079. |
| F7 | Low | "T008 pins" the pool: the test is T005. | Corrected. |
| F8 | Low | R13's list of new reasons lacked `credential_unreadable`. | R13 lists the contract's seven. |
| F9 | Low | T056, in request 3, would add two reasons that only request 4 builds. | T056 names its six. `credential_unreadable` and `credential_is_callers` come with T070. |
| F10 | Low | This plan's correction quoted SC-012's wording loosely. | It gives the wording SC-012 has. |
| F11 | Medium | T046, T060, and T078 walked the quickstart without the standing rules' check instance and ports. | Each says "on a check instance by the standing rules". |
| F12 | Low | Phase 1's row said it is shown by quickstart section 1, which needs the stand-in's `--host` from phase 2. | The row names the hand checks request 1 can make. |
| F13 | Low | Where the token's rule lives was said three ways. | `config.py` holds `TOKEN`, and `agent_tokens.py` imports it (R8, T035). |
| F14 | Low | The map named "no proxy" (FR-025), and no task asserted it. | T028 sets `HTTPS_PROXY` and `HTTP_PROXY`. |
| F15 | Low | "Bearer or another kind, as alternatives" had no case. | T027 has it. |
| F16 | Low | SC-010's two minutes were measured by no task. | T078 times the walk and records it. |
| F17 | Low | FR-003 and FR-028 both say that nothing configured changes nothing. | No change: FR-003 already defers to FR-028's exceptions. |
| F18 | Low | Two scenarios still said "allowed host". | "Agent host". |
| F19 | Low | T021 checks what T019 and T020 edit, so it could not run beside them. `agent_registry.py`'s list lacked T017. | T021 after both. T017 is listed. |
| F20 | Low | The data model said every transition of a token moves its version, including one found when a link is made. | That one moves nothing. |

## What is asked of the owner

Nothing before phase 1. No CI file, `.gitleaks.toml`, coverage floor, `web/vitest.config.mts`, `web/playwright.config.ts`, or the constitution is changed by the plan.

## Implementation Notes

### Request 1 (2026-11-30): where an agent may be

**Starting point (T001)**, on the branch as made from `main` at `20103f0`:
- the service suite passed 2,591 tests, with 163 skipped, at 92.27% without the Postgres tests;
- the web app passed 832 tests at 97.57% statements, 94.18% branches, 97.38% functions, and 98.1% lines.

T002 made `freyja_test_remote`, where the Postgres tests pass.

**Names chosen** where the tasks left them open:
- `config.py`:
  - `AgentHosts`, `agent_hosts()`, `agent_host()`, `host_key()`;
  - `is_placed()`, `is_remote()`, `is_forbidden_destination()`, `carried()`;
  - `NOT_PLACED`, the refusal's sentence;
  - `canonical_address(url, hosts=())`, where `hosts=None` checks the form alone.
- `agent_transport.py`: `CheckedTransport`, `CheckedBackend`, `ForbiddenDestination`, `trusted_context`, and `resolve`, the seam.
- The registry: `agent_hosts`, as an argument and a property, and `HOST_NOT_ALLOWED`. `_why_not_in_use` became the public `why_not_in_use`.
- `AddressScrubber.scrub_hosts` and `AddressScrubber.keep_name`.
- `AgentLink.foreign`, for text a library or the agent wrote.

**Built differently from the plan or the tasks:**
1. **Environment entries are judged through a context variable.** An environment agent's address is judged against the agent hosts through a context variable set while `Settings` is read (`_HOSTS_BEING_READ`), not in a model validator of `Settings`. An error therefore keeps the location it had, `a2a_agents.<name>`, which `tests/test_a2a_config.py` asserts. An entry the service makes itself, for a saved agent's link, is not judged: the registry places saved agents.
2. **The routes' placement check keeps the 422's shape.** The routes check placement and raise `RequestValidationError`, so the 422 has the shape every rule of an address gives and the console reads: `loc` `["body", "url"]`, with `msg`. The request's model and the store check the form only. The store's refusal of a remote address (`tests/test_saved_agent_store.py`, case `not-local`) became a refusal of a host that is no name. Placement is checked by the route before anything is requested, and again by the registry, which does not use an agent that is not placed.
3. **A host that is an agent's name is never removed.** Research R12 had the log record factory protect an argument that is exactly an agent's name, and a first build left the service's own records to whole addresses only. The build that stands is simpler and closes a gap the first one had: the service logging a model's or a library's error that names a host would keep the host.
   - A host that equals a known agent's name is never removed by itself anywhere (`keep_name`). After review this holds only for an agent whose own host is that word, and only for an agent that is saved or named in the environment: told by every link and by the registry, not by the add route, so an add that is refused keeps no name.
   - Every other remote host by itself is removed from every log record, from `describe`, from card details, from the worker's lines, and from the error the list of threads keeps.
   - This is FR-023's exception, applied where it arises. FR-029 asks the tests' hosts to differ from every name.
4. **A gap that T007's test found.** `PATCH` on a saved agent that is not in use only because its host is not listed was accepted: the route's check asked whether the environment overrides the agent, not every reason it is not in use. It now asks `why_not_in_use`.
5. **Suppressions, against the standing rule "no new Ruff suppression".**
   - Two Ruff suppressions in `agent_transport.py`, one for each `timeout` parameter of httpcore's `AsyncNetworkBackend` interface (`ASYNC109`), whose name the interface fixes. Their reason is beside them, as AGENTS.md asks. The test's stand-in backend has the same one.
   - A `cast` gives httpcore's `AnyIOBackend` its interface. httpcore defines a stand-in class with no methods for when anyio is missing, and pyright reads that one.
6. **An existing test changed.** `tests/test_addresses.py` expected `destination` to refuse a remote address. It now gives `//host:port`, as FR-005 has it.
7. **A failure's cause chain.** A failed name resolution reaches httpx with `socket.gaierror` as the context of httpcore's error, not its cause. Request 3's classifier (R10) walks `__context__` as well as `__cause__`.
8. **Web fixtures updated now.** The web app's fixtures held feature 005's sentence for an address not on this machine (`NOT_THIS_MACHINE` in `web/e2e/api.ts`, `agent-form.test.tsx`). They now hold `NOT_PLACED`'s sentence, the one the service sends since this request, instead of waiting for request 2.
9. **Order of work.** The code of T010 to T018 was written before its tests. Two tests were shown failing on purpose instead:
   - the remote part of the address proof, by turning bare-host removal off;
   - the pin of httpx's pool (T005), by its design: it fails when the request is not resolved through the seam.

**Review of the diff (T022)** by a reader that had not written it, given the files and six questions. It found four medium and six low problems. Each was checked against the code and fixed in this request, with a test that fails without the fix, apart from the two the last item names:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | Medium | An environment agent at a remote address the saved form refuses (with a query) was given a local destination by the registry's fallback. A saved local agent on that port was then refused as the environment's, and a saved remote one was not. | The fallback writes `//host:port` for a remote address. `test_agents_remote.py` |
| 2 | Medium | `keep_name` kept any agent's name out of bare-host removal, for every host, and the add route told it before the card was read. A refused add could switch the removal off for another agent's host. | A name is kept only for its own agent's host, and only for agents saved or named in the environment (note 3). `test_addresses.py` |
| 3 | Medium | A host followed by a colon (`host:443`, `host: Name or service not known`) was not removed. | A name or IPv4 host may be followed by a colon, and a port written after it goes with it. Without that, a card cleaned while its host was known at another port kept a port that no later pass could find. The full suite found that case when the fix first ran. `test_addresses.py` |
| 4 | Low | The setting accepted this machine in shorthand: `127.1`, `0x7f000001`, `2130706433`, `0`, `*.localhost`. | Refused. The check at each connection already refused them. `test_agent_hosts.py` |
| 5 | Low | A move to a place not listed was checked after the agent was looked up, so it could answer 404 or 409 first. | Checked before. |
| 6 | Low | The web app's fixtures held the old sentence. | Updated (note 8). |
| 7 | Low | An environment entry handed to the registry other than through `Settings` was not judged. | The registry refuses it at start. `test_agents_remote.py` |
| 8 | Low | The scrubber compared an IPv6 host as written, so `[2001:db8:0::7]` was not found as `2001:db8::7`. | Compressed. `test_addresses.py` |
| 9 | Low | A TLS context was made, and the trust store parsed, for every link and card read. | One context for each place the store is read from (`SSL_CERT_FILE`, `SSL_CERT_DIR`). |
| 10 | Low | Left as they are. The wording of a refused environment entry, and of an address whose host is no name, changed with no agent host set; these are errors, not behavior FR-028 counts. `fd00:ec2::254`, a cloud's metadata address that is not link-local, is outside FR-005a as written. | Not changed. |

**Checked by hand (T023)**, on `freyja_check_006`, port 8030, from an environment file of its own:
- the service starts with `FREYJA_A2A_AGENT_HOSTS` set;
- `POST /agents` at a host not listed is refused with 422 and the rule's sentence, and nothing of the host is logged;
- a listed host that does not resolve is refused as `no_answer`, until request 3 gives it `name_unresolved`;
- an environment agent at a host not listed stops startup, naming the agent and not the host.

### Request 2 (2026-11-30): environment agents' tokens, and when a token is sent

**Names chosen:**
- `config.py`:
  - `TOKEN`, the rule. `CALLER_TOKEN` is kept as its alias.
  - `A2aAgentConfig.token`.
  - `_agent_token_is_a_callers`.
- `agent_tokens.py`: `is_a_token`, `token_hint`, `equals_a_callers`, `HINT_LENGTH`.
- `agent_cards.py`: `Credential`, `card_credential`, `card_code(card, has_token=)`, and `read_card(..., has_token=)`.
- `a2a_agents.py`: `BearerToken`, `CredentialElsewhereError`, `AgentLink.token`, and `AgentLink.credential`.
- `addresses.py`: `TokenScrubber.set(tokens, group=)`, `TokenScrubber.add(tokens, group=)`, `AGENT_WITHHELD` (`[agent token]`), and `scrub_about_agents`.
- `Agent.token_hint` and `Agent.credential` in the answers. In `web/lib/agents.ts` both are optional, so the web fixtures need no change until request 4 shows them.

**Built differently from the plan or the tasks:**
1. **What a card's list means.** In the protocol's types, a card's or a skill's repeated `security_requirements` is a list of alternatives, any one of which meets the requirement, as OpenAPI's `security` is. Each entry names schemes that are needed together. `card_credential` reads it so: "bearer or nothing" asks for nothing, and "bearer or an API key" is met by a bearer token.
2. **Where an environment agent's token is compared with callers'.** The comparison is made in the `Settings` validator that reads the callers, which are read after the agents. Its error names the agent and has no location of its own (`a2a_agents.<name>`). The rule of a token, and a token on an address with a user name, are refused by the entry itself, with that location.
3. **Who wrote what, and where.** Two agents of this session wrote, in parallel and on files of their own:
   - the stand-in's new abilities (T025, T034);
   - T028's and T029's tests.

   T028's tests are in `tests/test_agent_credentials_wire.py`. `tests/test_agent_credentials.py` holds T027's, what a card asks for.
4. **Existing tests changed** for FR-028's exceptions:
   - `stub_card` gained `security_kind="api_key"`. A test that meant "a card Freyja cannot use for its credential" keeps meaning `auth_required` by asking for an API key. A bearer card now gives `credential_missing`, and `test_agents_check.py` and part 2 of the address proof check it as a code of its own, which is one more check and two more log lines there.
   - `auth_required`'s sentence changed in three files.
   - `token_hint` and `credential` were added to the field sets of `test_agents_api.py`.
   - `SENTENCES` holds ten codes.
5. **T031 is narrower than written.** It runs the orchestrator in both modes, with a remote agent that has a token beside a local one. It does not cover the subagent, a background run, a console run, or a caller's thread: the gate's classification is one piece of code for every kind of run, and takes nothing from a link.
6. **Two observations of T029's author.** Neither is covered by a rule, and both are left as they are:
   - The log record factory keeps an argument that is not text as the object it was, when cleaning changed nothing at the time. A library that changes that object later, as the SDK's own server does with an event, can show a token to a handler that formats late. The proof formats each line as it is written, as the service's handlers do.
   - The SDK's error for a redirect it was given names the redirect's target. That target is no agent's address, so it reaches the model's error result as written.

**Checked by hand (T046)** on `freyja_check_006`, port 8030, with the stand-in agent on 9988 served on this machine's network address with `--token`, and the stand-in model on 9987 as the active profile:
- the service starts, and warns that `stub`'s token goes without encryption, naming the agent only;
- the card was read without `Authorization`;
- `GET /agents` gives `token_hint` `0001` and `credential` `bearer`;
- `handoff stub say hello` paused, was approved, and reached the stand-in with `Authorization`;
- without the entry's token, the agent is unreachable with `credential_missing`, and only its card was read;
- with a stand-in that asks for nothing, `credential` is `none`, and the hand-off went without the header;
- the service's log held neither token, nor the host's address.

The quickstart's steps held, with the standing rules' ports in place of its own.

**Review of the diff (T045)**, by a reader that had not written it, given the files and six questions. It found no path that sends a token with a card's request, to another place, or to an agent whose card asks for none. It found one medium and three low problems:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | Medium | A card's text was cut to 4,100 characters before it was cleaned. A token of up to 4,096 characters that began before the kept 2,000 and ran past the cut kept a part of itself, in the card details, `GET /agents`, and a tool's description. | The text is cleaned over the kept length and three times the longest token. `test_agent_credentials.py` |
| 2 | Low | What a card asked for was left as it was when a reading found the card could not be used. | Noted at every reading. `test_agent_credentials.py` |
| 3 | Low | An agent could give its token as a task's or a conversation's id, which is written into the thread as it is. | Such a reply is malformed. `test_agent_credentials.py` |
| 4 | Low | A call under way keeps the client it started with, so its polls carry the token for the rest of the call when a check meanwhile finds the card no longer asks for one. A connected link reads its card again at an operator's check, a new link, or a start, as feature 005 has it. | Not changed: every call that starts afterwards uses the new client. |

Each fix's test was shown failing without the fix.

Fix 1 changed one more existing test: `test_agent_cards.py` pinned the length cleaned before the cut at 4,100, and pins 2,000 and three times 4,096 now, with its time limit unchanged.

### Request 3 (2026-11-30): refusals, and a reason for each failure

**Names chosen:**
- `agent_cards.py`:
  - `RefusalCode` (`credential_refused`, `undeclared_credential`) beside `CardCode`, which gains `card_needs_credential`, `certificate`, `host_forbidden`, and `name_unresolved`; `ProblemCode` is either.
  - `Refusal`, a refused call's code and sentence, beside `CardProblem`.
  - `failure_code(exc, *, card=False, presented=False)`, which walks causes and contexts (`_chain`); `call_problem(exc, *, presented)` turns its code into the problem a link records.
- `a2a_agents.py`:
  - `AgentLink.problem`, `AgentLink.refused` (a property over the refusal the link keeps), `AgentLink.presents` (whether its client presents the token).
  - `AgentLink.failed_call(exc, *, request, presented=None)`, which classifies a call's failure, records it, and logs a refusal; `AgentLink.accepted()`.
  - `mark(..., problem=)`; `SendOutcome.refusal`; `_lift_refusal`, which lifts a refusal when an acknowledgment arrives.
- `a2a_tools.py`: `refused_text`, and `_unreached`, the cancel's failures.
- `delegation_worker.py`: `_check` returns whether it asked the agent; `_unchecked(..., marked=)`.
- The stand-in's `declare_token=False`: a token required that the card does not declare.

**Built differently from the plan or the tasks:**
1. **A refusal is a class of its own.** `Refusal` stands beside `CardProblem` instead of widening its code, so `AgentCheck.reason` and `agent_unusable`'s reason keep to the codes a card read can find, and pyright holds the two apart.
2. **The undeclared credential's error result.** The contract words only the refused token's: "Agent '<name>' refused the credential Freyja presented." An agent that refuses for a credential its card does not declare gives "Agent '<name>' asks for a credential its card does not declare." Either takes "The task stays pending." for a task that exists and is pending.
3. **T055 needed no new code in the registry.**
   - The start warning already words each reason by its sentence, so it covers the four new ones.
   - When a reason is found later, the hand-off, the worker, and the check route each say so, as before. A refused request is logged by the link, naming the agent, the request (`message`, `task status`, `cancel`), and the sentence.
   - The registry's warning function only says so in its docstring.
4. **A refusal stands across a success.**
   - Neither a check nor any other request that succeeds lifts a refusal: a cancel the agent accepts, or a task's status it gives. The agent is listed with the refusal until one of FR-017's three events, as the worker keeps to it.
   - A check still answers `usable: true` when the card can be used, since a check does not say whether the token is accepted (FR-025).
   - The test author found this first. The review found the same through another success (finding 2).
5. **A hand-off whose task check is refused** after the acknowledgment is an error result, "… refused the credential Freyja presented. The task stays pending.", and its task is kept as pending (review, finding 3).
6. **The worker reads one task at a time until a request was made**, then the others together, so a round meets one refusal (review, finding 5). A round whose first read meets no answer can take two call limits instead of one.
7. **The list's reasons.** `Agent.reason` is a sentence, not a code, so the two refusal codes are added to the list in a comment of `schemas.py` and in the contract's description of `reason`.
8. **`CONTRACT` in `tests/test_agents_address_nowhere.py` is unchanged.** No refusal code was added: the four card reasons are values of `agent_unusable`'s `reason`. The address proof gained a part for the six reasons instead, and its check part drives `card_needs_credential`.
9. **With the feature off.** FR-017 holds for every agent, a local one included. An agent with no token whose card asks for nothing and that answers a call 401 or 403 now gives `undeclared_credential`, and the worker reads none of its tasks until a message to it is accepted. On `main` it gave "answered with an error: HTTP Error 401 …" and its tasks were read every round. The review raised this (finding 7) against FR-028, which does not list it; it is left as FR-017 has it. FR-028's exceptions cover the rest: a card answered 401 or 403 (`card_needs_credential`), and a certificate refused by the machine's trust store (`certificate`).
10. **Existing tests changed:**
    - `test_agent_cards.py`: 401 and 403 left the `no_card` cases; `SENTENCES` holds 16.
    - `test_agents_check.py`: the failing check runs over the card-read codes apart from the three of a connection, which an in-process stand-in cannot give, and gained `card_needs_credential`.
    - `test_agents_address_nowhere.py`: the check part runs over the same codes. Its counts moved from 15 to 16 results, and from twice 12 to twice 13 "Agent checked" lines.
11. **Who wrote what.** An agent of this session wrote T049's and T050's tests, on files of its own: `tests/test_agent_refusals.py` and the two proofs' new parts. It raised two points: item 4, and an answer's result, which had no "The task stays pending." Both were fixed with a test shown failing first.
12. **T048's chains** are built with the SDK's own `handle_http_exceptions` and httpx's own mapping of what its connection pool raised, over a pool a test gives `_pool` (the attribute R3 pins).

**Review of the diff (T059)**, by a reader that had not written it, given the files and the task's three questions. It found no way to send a refused request again. It found three medium and six low problems:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | Medium | `send_message` lifted the refusal when a call ended, if its message had been acknowledged at any time. A refusal the worker met while an earlier-acknowledged stream was still open was lifted when that stream ended, and the next round presented the refused token. | The acknowledgment lifts a refusal when it arrives (`_lift_refusal`); the end of a call lifts nothing. `test_a_refusal_met_after_a_message_was_accepted_stands_when_its_call_ends` |
| 2 | Medium | A request that succeeded, a cancel or a task's status, listed a refused agent as reachable, while the worker still read none of its tasks. | The link keeps the refusal, and a success leaves it listed until FR-017 lifts it. `test_a_request_that_succeeds_does_not_list_a_refused_agent_as_reachable`, and the check's case |
| 3 | Medium | A hand-off whose task check was refused after the acknowledgment returned the pending text, a success saying Freyja would report back. | An error result, "… The task stays pending."; the task stays pending. `test_the_hand_off_s_polling_stops_at_a_refusal_and_leaves_the_task_pending` |
| 4 | Low | A cancel's and the worker's refusal was classified by the link's client after the call, which a reading meanwhile could have replaced, so `credential_refused` could read as `undeclared_credential`. | Whether the token went is taken before the call, as `send_message` did. `test_a_refused_cancel_is_classified_by_the_client_it_went_with` |
| 5 | Low | The worker read the first task alone, but a first task that needed no request let the others be read at once, each meeting the refusal. | Tasks are read one at a time until a request was made. `test_a_round_reads_one_task_until_a_request_was_made` |
| 6 | Low | An answer to a task given up or ended said the task stays pending. | Only for a pending task. `test_a_refused_answer_says_the_task_stays_pending_only_while_it_is` |
| 7 | Low | With the feature off, a local agent with no token that answers 401 or 403 is now refused, which FR-028 does not list. | Not changed: FR-017 asks for it (item 9). |
| 8 | Low | `docs/agents.md` gave "The task stays pending." for a cancel only, and missed the refused check of item 5. | Corrected. |
| 9 | Low | A new `# noqa: B904` in `test_agent_cards.py`, against the standing rule. | The error's context is set without a suppression. |

Each fix's test was shown failing without the fix.

**Checked by hand (T060)** on `freyja_check_006`, port 8030, from an environment file of its own, with the stand-in agent on 9988 at this machine's network address asking for `sk-recognizable-key-0001`, and the stand-in model on 9987 as the active profile:
- With `sk-recognizable-other-0002` for `stub`, `handoff stub hi` paused, was approved, and gave "Agent 'stub' refused the credential Freyja presented."; the run completed.
- The stand-in received one message request, with the header.
- `GET /agents` gave `stub` as `unreachable` with "The agent refused the credential Freyja presented.", and `GET /tools` gave the same `error`.
- The service logged the refusal naming `stub`, the request, and the sentence.
- Restarted with the right token and a call limit of 3 seconds, `handoff stub slow 600` left a task pending. Then the stand-in was restarted asking for the other token. The worker made one refused `tasks/get`, and none over the next 35 seconds of 2-second rounds. The task stayed pending, and the agent was listed with the refusal.
- Neither log held either token, nor the host's address.
- The quickstart's step held as written. An environment file read by `uv run --env-file` needs its JSON values quoted, which the quickstart, setting them in the shell, does not.
- The walk was made before the review's fixes. None of them changes what it went through, a streaming agent's refused message and a worker's refused read; the suite covers each fix.

### Request 4 (2026-11-30): saved agents' tokens in the console

**Names chosen:**
- `runtime/saved_agents.py`:
  - `StoredToken` (`encrypted`, `hint`);
  - `TokenChange`, where None keeps the token, a `StoredToken` sets it, and `REMOVE` (`"remove"`) clears it;
  - `token_changes`, what a change does to the token's columns;
  - `same_place`, the scheme, host, and port of two kept addresses;
  - `SavedAgentRecord.link_key`.
- `delegates/agent_tokens.py`:
  - `encrypt_token` and `decrypt_token`;
  - `TokenSecretMissingError` and `TokenUnreadableError`. The tasks named them without the suffix, which Ruff's N818 refuses;
  - `callers_in_force`, the callers' tokens an agent's must not equal: none while feature 009 is off.
- `AgentLink.link_key` and `AgentLink.withheld`, the reason a saved agent's stored token cannot be presented.
- `AgentRegistry(..., secret=, caller_tokens=)` and `AgentRegistry._token_of`.
- The two new codes: `credential_unreadable` and `credential_is_callers`.
- `api/schemas.py`: `CREDENTIAL_RULE`, the token's 422 sentence; `AgentToken`; `AgentUpdate.token_sent`.
- `api/agents.py`: `_stored`, the token checked, scrubbed, and encrypted before anything is requested; `_log_token`; `A_CALLERS_CREDENTIAL`. These avoid the word "token" beside a string, which Ruff's S105 takes for a password.
- The console: `CREDENTIAL_UNREADABLE`, `tokenUnreadable`, `sendsInClear`, and `samePlace` in `web/lib/agents.ts`.

**Built differently from the plan or the tasks:**
1. **A stored token that cannot be presented leaves the agent unusable whatever its card asks**, as FR-009 says: "unreachable with that reason". The link reads the card and nothing more, and gives `credential_unreadable` or `credential_is_callers`, also when the card asks for no credential.
2. **A token entered with an add starts at `token_version` 0.** The link is new anyway. Every later change of the token moves the count.
3. **A new link keeps what the card asked for.** A link made after a change of the token alone keeps the `credential` of the link it replaces at the same address, since a token change reads no card (review, finding 2). Its state is `not_tried` until it is used or checked, as for any new link.
4. **The FR-019 warning for a saved agent** is the registry's, when it makes a link with a token for a remote `http` address: at a start, and on each instance when it takes up a change.
5. **The console tells an unreadable token by the reason's sentence**, the one constant `CREDENTIAL_UNREADABLE`, since the list gives a sentence and no code. The contract adds no field for it.
6. **A Semgrep mark.** The rule `python-logger-credential-disclosure` takes the word "token" in the format of the FR-027 line for a secret being logged. The line logs the agent's name and one of four fixed words, so it carries `# nosemgrep` with that reason, as AGENTS.md asks.
7. **Who wrote what.** Two agents of this session wrote, on files of their own:
   - the service's tests: T062, T063, and the proofs' new parts;
   - the console side: T064, T071 to T074, and T075's web parts, `docs/web-console.md` among them.
   The console's stubs first held a `secret_not_configured` sentence of their own, and now hold the service's.
8. **Existing tests changed:**
   - `test_agent_cards.py`: `SENTENCES` holds 18.
   - `test_agents_check.py` and the address proof's check part: the two stored-token codes are left out of the codes a card gives.
   - `test_agents_api.py`: the two stand-ins of `read_card` take its new `has_token`.
   - `test_agents_address_nowhere.py`: `CONTRACT` gains `secret_not_configured` and `token_not_allowed`, and the last test's guard names part 8.
   - `web/e2e/agents-manage.spec.ts`: three text boxes in the form, since Playwright counts the password field as one.

**Review of the diff (T077)**, by a reader that had not written it, given the files and the task's three questions. It found no way to read a stored token back, to present one at another scheme, host, or port, to let a run in progress see a new token, or to keep a typed token in the console. It found five low problems:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | Low | A move that also sent `token: null` was logged as "discarded by the move", not "removed". | Logged as removed. `test_adding_replacing_removing_and_discarding_a_token_are_logged_naming_the_agent_only` |
| 2 | Low | After a change of the token alone, the agent's `credential` was null until the new link read a card, so the console lost "Asks for a token". | The new link keeps the replaced link's `credential` (item 3). `test_a_change_without_a_token_keeps_it_with_one_replaces_it_and_with_null_removes_it` |
| 3 | Low | A saved agent's token was compared with the callers while feature 009 was off, and an environment agent's was not. | Both compare only with the callers in force (`callers_in_force`). `test_a_caller_s_token_is_no_agent_s_token_only_while_callers_are_in_force` |
| 4 | Low | A repeated phrase in `docs/web-console.md`. | Corrected. |
| 5 | Low | Existing tests changed where no task names them. | Named in item 8. |

Each fix's test was shown failing without the fix.

**Checked by hand (T078)** on `freyja_check_006`, port 8030, from an environment file of its own, with the console on 3030 from `pnpm dev`, the stand-in agent on 9988 at this machine's network address asking for `sk-recognizable-key-0001`, and the stand-in model on 9987 as the active profile:
- Steps 2 and 3 were driven in the console by a Playwright script against the real service.
  - The add asked first to confirm that the token goes where others on the network path can read it.
  - The card then showed "Token ends in 0001" and "Asks for a token".
  - A task handed work to `stub` and was approved. The stand-in saw the card request without the header and the message with it.
  - The reopened form's Token field was empty, with "Leave empty to keep the stored token", and the page held no token.
  - Timed from opening the form: 0.4 seconds to the card, and 1.7 seconds to the stand-in's record of the hand-off, against SC-010's two minutes. These are a script's times; a person typing takes longer, well within the two minutes.
- Steps 4 to 11 were walked through the API:
  - the other token gave "Agent 'stub' refused the credential Freyja presented." and the refusal's reason; the token changed back worked again;
  - a port not listed was refused with the rule's 422, and nothing changed;
  - with the port listed and the service restarted, a move without a token was refused with `credential_missing`, and nothing changed; the move with the token was saved with "0001";
  - a restart kept it;
  - with another `FREYJA_SECRET_KEY` the service started, read only the card, and listed the agent with `credential_unreadable`; removing the token cleared the hint.
- Each change of the token was logged by the agent's name alone, and the FR-019 warning each time a link was made with it. No log held either token or the host's address.
- The quickstart held as written. `pnpm dev` answers the browser at `localhost`, not `127.0.0.1`, whose requests to its development resources it blocks; the quickstart names neither.

### Request 5 (2026-11-30): the proofs over everything, the quickstart walked, the documents read

**Names chosen:**
- `tests/nowhere.py`:
  - `drive_everything`, the one drive the token proof and the address proof share;
  - `LEVELS` and `logging_at`, which lowers the service's logger after the application starts;
  - `CALLER_KEY`, the caller's token.
- The address proof's part 9.

**What the proofs found (T083):**
- No token, no address, and no remote host got out, in any of the four proofs, at DEBUG or at INFO.
- Each proof was shown to catch a leak: the token proof and the index proof fail with the token scrubber switched off, and the index proof with the host scrubber off. This was done with a plugin kept outside the repository; nothing of the service was changed.
- One thing about the proofs themselves. Their runs "at DEBUG" never captured the service's own debug lines: `configure_logging` raises the `freyja_agent` logger to INFO when the application starts, after `caplog.at_level` was entered. `logging_at` lowers it after startup, as `test_a2a_progress.py` already did. Nothing new was found with it lowered; the service writes two debug lines.

**What the walk of the whole quickstart found (T084)**, on `freyja_check_006` from an environment file of its own, with a stand-in collector receiving the telemetry:
- Sections 1 to 4 held, in order. The console's steps of section 3 were walked in request 4; here section 3 was walked through the API.
- In section 4, no token and no host were in:
  - the log;
  - `GET /threads`, or any thread's state;
  - any run's stream;
  - the 15,940 bytes the collector received.

  The host was only in `url` of the saved agent in `GET /agents`.
- **One gap no test covered**, in section 2, step 3. An agent with no token whose card asks for one was listed as unreachable with `credential_missing` and read only its card, as it should be, but its `credential` was null, where FR-022 and the contract give what the card asked for: `bearer`.
  - Cause: `read_card` refused the card for the missing token before the link noted what it asks for.
  - The link now reads the card whatever the token and decides itself, once it has noted what the card asks for. `test_what_a_card_asks_for_is_known_when_it_asks_for_a_token_none_is_configured_for`, shown failing first.
  - With it, a card that asks for a token and also accepts no text, or offers no JSON-RPC interface, gives that reason before `credential_missing`.

**The documents read against the code (T085, T086):**
- `FREYJA_SECRET_KEY` was described as protecting LLM keys alone, in `.env.example`, the README's Configuration table, `docs/models.md`, and `src/freyja_agent/AGENTS.md`. Each now names saved agents' tokens too.
- `tests/AGENTS.md` now names feature 006's test files, and the shared drive of `nowhere.py`.
- Every setting is in `.env.example` and in the README's table.
- The 003 configuration contract, the 005 `openapi.yaml`, and `contracts/agents-api.md` agree with the routes as built.

**Coverage against T001 (T087):**
- The service: 92.27% then, 92.55% now without the Postgres tests, and 97.09% with them.
- The web app: 97.57%, 94.18%, 97.38%, and 98.1% then; 97.6%, 94.36%, 97.47%, and 98.17% now.
- No floor was raised: that waits for the owner's word.

**Every gate on the finished branch (T088):**
- `pre-commit run --all-files`: passed, changing nothing.
- `pnpm test:e2e` in both browsers: 350 passed.
- The Postgres tests on `freyja_test_remote`: 3,086 passed.
- Semgrep: no finding. Trivy over the source: exit 0.
- The service's image, built with `--network host`: Trivy found no HIGH or CRITICAL vulnerability. In the image, `ssl.create_default_context()` and the service's `trusted_context()` each load the image's 118 authorities.

**Built differently (T089):**
1. **A third recognizable token.** The caller of the drive holds `sk-recognizable-key-0003`, since an agent's token may not equal a caller's. It has the shape `.gitleaks.toml` already lets through, as `PROFILE_KEY` and the A2A proof's wrong token on `main` do.
2. **Who wrote what.** Two agents of this session wrote T080 and T081, and T082, on files of their own.
3. **T090** drops `freyja_test_remote` once this request is merged, and is left until then.
4. **T045**, request 2's review, which plan.md records, was left unchecked in `tasks.md` by request 2 and is marked here.

## Convergence (2026-12-01)

`/speckit-converge` ran after request 5, then `/speckit-implement`, in a loop until only low gaps remained. Each pass was made by readers that had not written the code, given the artifacts and the code and not the conclusions, and each finding was checked against the code before it became a task.

**Pass 1** (two readers, by area) checked:
- 30 requirements, 15 success criteria, 41 scenarios of the four stories, and 14 edge cases;
- 16 plan decisions;
- the six principles.

It appended Phase 8, T092 to T101:

| Task | Severity | Gap | Built |
|---|---|---|---|
| T092 | High | A host with an underscore, which `FREYJA_A2A_AGENT_HOSTS` accepts, was not a host to the scrubber, so its address stayed whole. | `_` is a host character, at every boundary. |
| T093 | High | A saved agent whose token was removed was listed as `not_tried` with no reason, not as unreachable (US3-AC7). | Listed unreachable with `credential_missing` at once, with nothing read. |
| T094 | Medium | Every token sent to the routes joined the process's scrubber before any refusal; refused requests grew it without bound. | A token joins it once stored. |
| T095 | Low | A port in other digits than ASCII's was taken, and brackets around a name were dropped. | ASCII digits, and brackets for IPv6 alone. |
| T096 | Low | A stored token that cannot be read gave `auth_required` when the card asks for another kind. | The token's reason first. |
| T097 | Low | Three sentences of `.env.example` and `docs/agents.md`. | Corrected. |
| T098 to T101 | Low | FR-028's list of exceptions; SC-008's tests over other kinds of run; `keep_name` in a library's lines; a call under way presenting after a check. | Left open: a spec decision for the owner, or a departure this plan records. |

**Pass 2** found a regression of T094 (Phase 9). The token entered with an add or a move was no longer in the scrubber when the card's details were made, so a card that repeats it put it in the store in clear, and `GET /agents` returned it for an agent not in use.
- T102 (critical) cleans the details of the token being stored, with a scrubber of the request's own, and the token proof now searches the stored details.
- T103 adds T093's warning.

**Passes 3 and 4** found the same kind of gap on three more paths (Phases 10 and 11):
- a path-only move on an instance that had not made the agent's link (T104);
- a token entered by a change alone, which left the card kept from before uncleaned (T107);
- a move that removes or replaces the token, which left the new card holding the old one (T108).

Each was narrow: a card has to repeat the agent's own token, and two instances are needed for all but T107. Each still broke principle IV as written.

The rule that stands: every time card details are written, they are cleaned of every token the request handles and of the stored one, decrypted for the purpose; a token entered without a move cleans the details already kept (`_without`, `_details`, `_stored_token`, `_clean_kept_card` in `api/agents.py`).

T105 records this: an address glued to a longer name by an underscore, as in `conn_agents.example.com:8443`, is now kept as that longer name, as one glued by a hyphen always was. FR-023 removes a host only where it stands as a whole name. T106, a not-in-use agent in the token proof, is left open as low: T107's test reads the listing of an instance that holds no token.

**Pass 5** found three more (Phase 12):
- **T109 (critical).** A check that overlapped a token change wrote what it read with the old link, matched by `ref` alone, which leaves the token's version out. `replace_card` now takes a `link_key` and keeps nothing once the token changed. A two-part `ref` is still accepted, from a build of before.
- **T110 (high).** A long token repeated in a card's text could leave its start in the kept 2,000 characters: each token cleaned away shortened the text and brought in what the first cut split. `card_details` now drops the cleaned head's last margin, and cleans a longer head when too little is left, up to the whole text.
- **T111 (medium, if a build of before ever ran).** A start cleans each saved agent's kept details of its own stored token, for an agent not in use too.

**Pass 6** found two more (Phase 13):
- **T112 (critical).** A regression of T109: a change's cleaning, written under its key, was refused when another change of the token landed first, and its token stayed kept. It is now read and written again of the agent as it is.
- **T113.** The contract, `docs/agents.md`, the console's sentence, and the check's log line now say that a check keeps nothing when the token changed too.

What pass 6 rated low and is recorded here:
- **T110 changes two pathological texts with the feature off.** A text over 14,288 characters that cleaning shortens a lot, such as a long local address repeated, or a run of NULs, now keeps more and may be marked not cut, where `main` kept less. These are corrections, outside FR-028's list.
- **A test's name.** `test_a_very_long_text_is_cut_without_being_cleaned_whole` now pins a head of twice the first length for its text.

Each fix's test was shown failing without it. The scrubber's own tests are T092's: the address proof's new part passes without the fix, since the host's removal already covers that path.

**Existing tests changed by the convergence:**
- `test_agent_cards.py`: the head length cleaned (T110).
- `test_agents_check.py`: the check's log line (T113), and the two stored-token codes left out of the codes a card gives.
- `web/__tests__/components/agents/check-result.test.tsx`: the sentence (T113).

**Pass 7** found a regression of T112 (Phase 14). Its retry could write details read before another cleaning over that cleaning, putting the agent's current token back. Fixing each interleaving as it was found had not converged, so the cause was fixed instead:
- **T114 (critical).** Every write of card details that is made from an earlier reading is a compare-and-set: `replace_card` takes the details the writer read (`expected`), and writes only when the kept ones are still those, compared under the row's lock in Postgres. A change's cleaning reads and writes again until it lands or changes keep landing (three attempts, then a warning). A check's write keeps nothing over a cleaning made since.
- **T115, what FR-021 covers here.** The agent's token as it is. A token that was replaced is cleaned where an instance still knows it: in the request that replaces it, and in the process that stored it. An instance that never held it, or a process started after it was replaced, cannot recognize it, so a check made there can keep it again from a card that still repeats it. No code can close that without keeping replaced tokens, which principle IV argues against. T112's "neither token" holds for the requests that handle both, not over a restart.
- **T116.** The comments on `recorded` in `api/schemas.py` and `web/lib/agents.ts` now say that a token changed too.

**Pass 8** found T114 closing the race class for the agent's token as it is, and nothing critical or high. It found one medium and three low gaps (Phase 15):
- **T117 (medium).** `recorded` disagreed with its contract both ways. A check whose reading equalled the kept details answered false once another write had put those same details there, and a check answered true when only the token changed meanwhile.
  - Both stores now answer recorded when the kept details already equal those written, before comparing what the writer read.
  - The check compares `link_key`.
  - The contract, the docs, the console's sentence, the comments, and the log line say that a check keeps nothing when the agent was moved or removed, or its token or its card details changed, meanwhile.
- **T118.** The start's cleaning passes what it read, as every other such write does.
- **T119.** `_clean_kept_card`'s docstring says the agent's token as it is. Recorded with T115's limit: an instance that cannot read the stored token, under another `FREYJA_SECRET_KEY` during a rollover, cannot clean card details of it either.
- **Recorded, low.** A change's cleaning gives up after three lost races, with a warning, and the next start's cleaning removes the token.

**Pass 9** found T117 to T119 holding, and the reordering in `replace_card` reopening no race T114 closed. Nothing critical or high remains. One borderline medium gap was fixed (Phase 16):
- **T120.** A check that writes nothing compared only the agent's key to say whether it still stood, so it answered recorded after another instance's check replaced the details meanwhile. It compares the kept details too.
- The comment on `CardRecorded.recorded`, and the name of the console's test, now say that the token or the card details changed.
- **Recorded, low.** No test fails if the start's cleaning stops passing what it read. T114's store test covers the compare itself.

**Where the loop stopped.** Only low gaps remain:
- T098 to T101 and T106, each open in `tasks.md` and named above;
- the low notes of passes 6 to 9;
- T115's limit, and T119's.

**T090** dropped `freyja_test_remote`, after request 5 was merged and the convergence's Postgres tests had run, and `freyja_test_tokens`, made for an agent of request 4.
