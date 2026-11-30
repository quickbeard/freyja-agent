# Contract: the Agents routes, with agent hosts and tokens

This feature changes the Agents API of feature 005. That API's one contract is [`../../005-web-delegate-agents/contracts/openapi.yaml`](../../005-web-delegate-agents/contracts/openapi.yaml), which `tests/test_agents_address_nowhere.py` checks the routes against.

The additions below go into that file, each marked "Added by feature 006", in the phase that builds them (plan, Phases). They are not written there now, because that test would fail before the routes exist (research R13).

No route is added, and none is removed. Every route keeps:
- `refuse_other_origins`, so a request a browser marks as another origin's is refused with 403 `other_origin` before anything else (FR-026);
- `hide_input_in_errors`, so a 422 never repeats a value;
- 005's rules on versions.

## Requests

### `POST /agents` (`AgentCreate`)

| Field | Added | Rules |
|---|---|---|
| `url` | rule changed | A local address, as before, or one whose host and port are an agent host (FR-002). Any other address is refused with 422 `invalid`, with the message "The address must be on this machine or at a host and port this deployment names for agents." |
| `token` | yes | Optional. A string of 16 to 4,096 visible ASCII characters (FR-006). Read as a secret: never repeated by a refusal. |

### `PATCH /agents/{agent_id}` (`AgentUpdate`)

| Field | Added | Rules |
|---|---|---|
| `url` | rule changed | As above. |
| `token` | yes | Left out: the stored token is kept, unless `url` changes the scheme, the host, or the port, which discards it (FR-011). Such a change is refused with 409 `agent_unusable`, reason `credential_missing`, when the card at the new address asks for a bearer token. A string: replaces it. `null`: removes it. |

- A request that changes only the token is a change: it moves `version`, and must name the current one (005 FR-012).
- It gives up no task (FR-010).
- It reads no card and contacts no agent. So removing a token is never refused because the card asks for one (FR-010).

### `DELETE /agents/{agent_id}`, `POST /agents/{agent_id}/check`, `PUT /agents/mode`

Unchanged in shape. A check reads the card without the token. It reports what the card asks for and whether a token is present. It does not report whether the agent accepts the token (FR-025).

## New refusals

| Status | `code` | Routes | When |
|---|---|---|---|
| 409 | `secret_not_configured` | POST, PATCH | A token is given and `FREYJA_SECRET_KEY` is not set. The message names the setting (FR-009). |
| 409 | `token_not_allowed` | POST, PATCH | The token equals a caller's (FR-006). The message names the rule, not the value, and not the caller. |
| 422 | `invalid` | POST, PATCH | The token breaks FR-006, or the address is neither local nor at an agent host. The message names the rule. |

`agent_unusable` (409 on POST and PATCH) and `AgentCheck.reason` gain the codes of the next section that a card read can find:
- `credential_missing`
- `card_needs_credential`
- `credential_unreadable`
- `credential_is_callers`
- `certificate`
- `host_forbidden`
- `name_unresolved`

A saved agent whose card asks for a bearer token can be added only with a token. Without one, the add is refused with `agent_unusable`, reason `credential_missing`, and nothing is saved.

## Answers

### `Agent` (each item of `AgentList.agents`, and `AgentChanged.agent`)

| Field | Added | Meaning |
|---|---|---|
| `token_hint` | yes | `string \| null`. The token's last four characters, or null when the agent has no token. For an environment agent too (FR-020). |
| `credential` | yes | `"none" \| "bearer" \| "other" \| null`. What the card asked for at the last read, or null when it was not read (FR-022). |
| `state` | unchanged | `reachable`, `unreachable`, `not_tried`, `not_in_use`. |
| `reason` | unchanged in shape | The sentence of the agent's problem. Each new reason below is one fixed sentence, holding no token, address, or text from an agent or a library (FR-016). |
| `url` | unchanged | A saved agent's address, which may now be remote. This field, in the Agents routes' answers, is the only place a remote address or its host is returned (FR-023). An environment agent's is never returned. |

The console derives one statement from these fields. "The token is not used" is `token_hint` not null with `credential` `none` (FR-022).

## Reasons and their sentences (FR-016)

| Code | Sentence |
|---|---|
| `credential_missing` | The agent asks for a bearer token, and none is configured for it. |
| `auth_required` | The agent asks for a kind of credential Freyja does not have. |
| `card_needs_credential` | The agent's card cannot be read without a credential. |
| `credential_refused` | The agent refused the credential Freyja presented. |
| `undeclared_credential` | The agent asks for a credential its card does not declare. |
| `credential_unreadable` | The agent's stored token cannot be read with the current FREYJA_SECRET_KEY; enter it again or remove the agent. |
| `credential_is_callers` | The agent's stored token is one this deployment accepts from a caller; enter another. |
| `certificate` | The agent's certificate was not accepted. |
| `host_forbidden` | The agent's host leads to an address agents may not be at. |
| `name_unresolved` | The agent's host name could not be resolved. |
| `host_not_allowed` | The agent's host is not one this deployment names for agents. |

`auth_required` keeps its code and takes the new sentence, replacing "The agent's card requires authentication, which is out of scope." (research R5, R18).

## Error results in a run

An error result the orchestrator receives keeps its 005 form, "Agent '<name>' could not be reached: …" or "… answered with an error: …".
- A refusal of the token gives "Agent '<name>' refused the credential Freyja presented. The task stays pending." for a task that exists, and "Agent '<name>' refused the credential Freyja presented." for a hand-off.
- An error result holds neither the token nor the agent's address or host (FR-020, FR-023).

## The catalog and the stream

- `GET /tools` keeps its shape. An agent's `error` there is the same sentence as `reason` above.
- The run stream gains no event and no code.
