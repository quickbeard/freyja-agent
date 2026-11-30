# Contract: Settings

Read from the environment at startup, through `Settings`. Neither can be changed while the service runs or through any route. Each goes into `.env.example` in the phase that first reads it.

| Variable | Default | Rule |
|---|---|---|
| `FREYJA_A2A_AGENT_HOSTS` | `[]` | A JSON list of `host:port` strings: the places, beside this machine, where agents may be reached (FR-001). At most 50. Not `FREYJA_ALLOWED_HOSTS`, which lists the names the service answers to. |
| `FREYJA_A2A_AGENTS` | `{}` | Unchanged, apart from one new optional field of an entry, `token`, and its address rule. See below. |

```text
FREYJA_A2A_AGENT_HOSTS='["heimdall.agents.internal:8443", "10.0.4.7:9000", "[2001:db8::7]:9000"]'
FREYJA_A2A_AGENTS='{"heimdall": {"url": "https://heimdall.agents.internal:8443", "token": "<16 to 4096 visible ASCII characters>"}}'
```

## An agent host

- **Host**: a name of letters, digits, hyphens, underscores, and dots (a name in another alphabet written in its `xn--` form), or an IP address, with IPv6 in brackets.
  - Capitals and one trailing dot are ignored.
  - An IP address is compared by its value.
- **Port**: always written, 1 to 65535.
- **Never an agent host**: `localhost`, a loopback address, the unspecified address, or a link-local address. This machine is accepted without the list.
- **Exact entries only**: no scheme, no path, no wildcard. Several agents on one host need one entry per port.

## An environment agent's entry

- **`url`**: local, as before, or with a host and port that are an agent host. A port the address leaves out is its scheme's usual one.
- **`token`**: optional. 16 to 4,096 characters, each a visible ASCII character. Not equal to the token of a caller in `FREYJA_A2A_SERVER_CALLERS` while feature 009 is on.
- **User name or password**: an address that carries one is refused when the entry has a token or the address is remote.

## What stops startup

Each of these stops startup with an error that names the variable, and the agent where there is one, and never an address, a host, or a token:

- `FREYJA_A2A_AGENT_HOSTS` that is not a JSON list of strings, or that has an entry without a port, with a scheme, a path, or a wildcard, an entry that names this machine or a loopback, unspecified, or link-local address, two equal entries, or more than 50;
- an environment agent whose address is neither local nor at an agent host;
- an environment agent's token that is empty or breaks its rule, or that equals a caller's;
- an environment agent with a token, or at a remote address, whose address carries a user name or a password.

## What warns and starts

- An agent with a token at a remote `http` address: the token can be read on the network path. The warning names the agent (FR-019).
- An agent that cannot be used for a reason of FR-016, as feature 005 warns for any agent (FR-027).

## With neither set

With no agent host and no token, the service is what it was before the feature, apart from what FR-028 lists (research R18).
