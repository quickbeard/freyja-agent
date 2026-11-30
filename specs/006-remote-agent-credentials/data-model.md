# Data Model: Delegate Agents on Other Machines, with a Credential

**Feature**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Research**: [research.md](research.md)

This is what the service keeps and holds for delegate agents after this feature. Only what changes is listed here. The entities of feature 005 are in [its data model](../005-web-delegate-agents/data-model.md).

The schema changes by one migration, the third in `MIGRATIONS` (`runtime/migrations.py`). Its checksum is added to `RELEASED` in `tests/test_migrations.py`. Like every migration, it only adds.

## Configuration (read at start, never stored)

### Agent host (`Settings.a2a_agent_hosts`, from `FREYJA_A2A_AGENT_HOSTS`)

| Part | Rule |
|---|---|
| host | A name matching `HOST_NAME` (ASCII; a name in another alphabet is written `xn--…`), or an IP address, with IPv6 in brackets. Kept lowercase, without one trailing dot; an IP address in its compressed form. Not `localhost`, not a loopback, unspecified, or link-local address. |
| port | 1 to 65535, always written. |

- At most 50 entries, none twice.
- Empty by default.
- Kept as a `frozenset[tuple[str, int]]`.
- Never shown by a route, and never changed while the service runs (FR-001).
- Unrelated to `FREYJA_ALLOWED_HOSTS`.

### Environment agent (`A2aAgentConfig`, one entry of `FREYJA_A2A_AGENTS`)

These fields are added to the entry, and the rest is unchanged:

| Field | Type | Rules |
|---|---|---|
| `token` | `SecretStr`, optional | 16 to 4,096 visible ASCII characters (FR-006). Not equal to any caller's token in force (R9). |

Checked in `Settings` after every field is read, since these rules need other settings:
- the address is local, or at an agent host (FR-002);
- an address that carries a user name or a password is refused when the entry has a token or the address is remote (FR-007);
- the token is not a caller's.

A failure stops startup, naming the agent and the rule, never the address or the token. The token is never printed: it is a `SecretStr` and `hide_input_in_errors` is set.

## Tables

### `freyja_agents` (feature 005), three new columns

| Column | Type | Rules |
|---|---|---|
| `token_encrypted` | text, nullable | The token, Fernet-encrypted under `FREYJA_SECRET_KEY` (R8). Null: no token. |
| `token_hint` | text, nullable | The token's last four characters, kept in clear, as a profile's `key_hint` is. Null exactly when `token_encrypted` is. |
| `token_version` | integer, not null, default 0 | Moves by one on every change of the token: entered, replaced, removed, or discarded by a move. With `id` and `address_version` it makes the link key (below). |

What happens to the other columns:
- **`url`** may now be a remote address (FR-002).
- **`destination`** keeps its form, `<port><path>`, for a local address. A remote address's is `//<host>:<port><path>` (R2), and the UNIQUE constraint covers both forms.
- **`version`** moves on a change of the token, as on any change (005 FR-012). Today a request that changes nothing does not move it; a request that changes only the token now does.
- **The revision** in `freyja_agents_state` moves with every change of the token, so every instance builds its next runs with it (005 FR-019).

**Migration 3**, in one transaction:

```text
ALTER TABLE freyja_agents ADD COLUMN token_encrypted text;
ALTER TABLE freyja_agents ADD COLUMN token_hint text;
ALTER TABLE freyja_agents ADD COLUMN token_version integer NOT NULL DEFAULT 0;
```

An older build reads and writes the columns it names and ignores these, so it keeps working on the newer schema. An agent with a token, on that build, is read without it. Its card then asks for a credential the build cannot present, so it is unusable there, and no message reaches it without its token.

## In memory

### `SavedAgentRecord` (`runtime/saved_agents.py`)

The record gains three fields:
- `token_encrypted: str | None`
- `token_hint: str | None`
- `token_version: int`

It gains one property:
- `link_key` = `f"{id}:{address_version}:{token_version}"`. A link is reused across sets of agents only while this is unchanged (R7).

`ref` keeps its form, `f"{id}:{address_version}"`. It is what a task carries, and it decides whether a task still belongs to the agent (005 FR-025).

### `AgentLink` (`delegates/a2a_agents.py`)

| Field | Meaning |
|---|---|
| `token` | `SecretStr \| None`. The token this link presents. It is decrypted once when the link is made, and lives as long as the link. |
| `credential` | `none`, `bearer`, `other`, or None before a card was read: what the card asked for at the last read (R5). |
| `problem` | A fixed code and its sentence (FR-016), or None. It replaces free text as the reason for every refusal this feature adds. The reason feature 005 records after a failed request to a local agent keeps its form (FR-016), cleaned of the token as well (FR-021). |
| `refused` | True from a refusal of the token until a message a run sent is accepted. The worker reads no task of a refused link (FR-017). A new link, made at a token change or at a start, begins False. |

### `TokenScrubber` (`delegates/addresses.py`)

- **Groups**: `callers`, filled by `Callers` as today, and `agents`, filled by the registry. Each group has its own replacement text (`[caller token]`, `[agent token]`).
- **Agent tokens are only added**: a token enters the `agents` group when a link is made with it and stays until the process ends.
- **Every log record** of the process is cleaned of both groups, through the record factory, as before.

### `AddressScrubber` (`delegates/addresses.py`)

- **Remote hosts**: it gains the set of remote hosts of the addresses it knows, registered with each address.
- **`scrub_hosts(text)`**: removes known addresses, and known remote hosts where they stand as whole names (FR-023, R12). `scrub(text)` is unchanged.
- **Agents' names**: the record factory is given the names of the agents it knows, so that an argument that is exactly an agent's name is never taken for a host.

## Fixed reasons (FR-016)

A reason is a code plus a sentence the service words. The codes this feature adds, with what each means:

| Code | When | Agent's state |
|---|---|---|
| `credential_missing` | The card asks for a bearer token and the agent has none. | unreachable |
| `auth_required` (sentence changed) | The card asks for another kind of credential, or for a bearer token together with anything else. | unreachable |
| `card_needs_credential` | The card's own request is answered 401 or 403. | unreachable |
| `credential_refused` | A request that carried the token was answered 401 or 403. | unreachable, and `refused` |
| `undeclared_credential` | A request to an agent whose card asks for no credential was answered 401 or 403. | unreachable, and `refused` |
| `credential_unreadable` | The stored token cannot be decrypted with the current secret. | unreachable |
| `credential_is_callers` | The stored token equals a caller's in force. | unreachable |
| `certificate` | The agent's certificate was not accepted. | unreachable |
| `host_forbidden` | The agent's host leads to a loopback, unspecified, or link-local address (FR-005a). | unreachable |
| `name_unresolved` | The agent's host name could not be resolved. | unreachable |
| `host_not_allowed` | A saved agent whose host and port are not an agent host at this start (FR-004). | not in use |

The sentences are in [contracts/agents-api.md](contracts/agents-api.md).

## Transitions

### A saved agent's token

```text
none ──enter──▶ stored ──replace──▶ stored
  ▲               │
  │               ├──remove──────────────▶ none
  │               └──move to another scheme, host, or port, no token given──▶ none
  └───────────────────────────────────────────────────────────────────────────┘

stored ──secret changed──▶ unreadable (computed when a link is made)
unreadable ──enter──▶ stored
unreadable ──remove agent──▶ (gone)
```

Each transition an operator makes moves `token_version`, `version`, and the revision, and gives up no task, apart from the move, which gives tasks up as 005 has it. The unreadable state moves nothing: it is found when a link is made.

### A link's refusal

```text
not refused ──request answered 401/403──▶ refused
refused ──message a run sent is accepted──▶ not refused
refused ──token changed, or service started──▶ (a new link, not refused)
```

While a link is refused, the worker reads none of its tasks. Tasks are given up only at the maximum age (FR-017).
