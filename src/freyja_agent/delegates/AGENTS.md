# `src/freyja_agent/delegates/`

The links to tool servers and to other agents, module by module. The commands, the conventions,
and the map of the other directories are in the `AGENTS.md` at the root of the repository.

- `mcp_servers.py` connects to the configured MCP servers (`open_tool_servers`, `ToolServer`, `default_connect`),
  applies the call time limit, records each server's status, and redacts `pass_env` values from
  everything a server link emits.

- `mcp_tools.py` turns each listed tool into a `DelegateTool`,
  classifies it from the `read_only` list (`classify`), and turns a result into text.

- `a2a_agents.py` is the link to one agent (`AgentLink`): making one contacts nothing, and
  `connect` reads the agent's card and builds the client, so nothing is sent over a link that
  holds no usable card. It pins every request to the configured address, sends messages and
  reads and cancels tasks under the call time limit, records each agent's status, and removes
  every known address from everything it emits (`describe`). A call's failure with a fixed
  reason is recorded through `failed_call`: a refusal marks the link `refused` and is logged
  naming the agent, and a message accepted clears it (`accepted`). A reply that names a task
  with an empty id or conversation id, or gives an id that is too long or holds a control
  character or a line break, is malformed (`malformed`), and nothing of it is kept, since
  an id is written into what the model reads line by line.
  `progress_text` says what of a
  status is a task's progress (feature 008): the text of a working status's message, cleaned
  and cut to `PROGRESS_LIMIT` characters, used by the hand-off and the worker alike.

- `agent_cards.py` reads an agent's card under one time limit and one size limit and says
  in the service's own
  sentence why a card cannot be used (`read_card`, `CardError`, the `CardProblem`
  codes), says what a card asks of a caller, no credential, a bearer token, or another kind
  (`card_credential`, feature 006), finds the fixed reason in a failure's chain of causes and
  contexts, a request refused 401 or 403, a certificate, a forbidden destination, or a name
  that does not resolve (`failure_code`, `call_problem`, and `Refusal` for a refused call), and cuts and cleans what a card says of its agent into the details that are kept
  and shown (`card_details`, `cleaned`).

- `agent_tokens.py` is an agent's token (feature 006): its rule (`TOKEN`, from the settings module),
  the last four characters that may be shown (`token_hint`), whether it is a caller's
  (`equals_a_callers`), and a saved agent's token encrypted and read under
  `FREYJA_SECRET_KEY` (`encrypt_token`, `decrypt_token`, `TokenSecretMissingError`,
  `TokenUnreadableError`). A link presents its token through the SDK's per-call hook
  (`BearerToken` in `a2a_agents.py`) only when the card it last read asks for a bearer
  token, and its client refuses to carry a credential to another place than the agent's
  address (`CredentialElsewhereError`).

- `agent_transport.py` is where a connection to an agent may go (feature 006): the
  transport of an agent at a remote address (`CheckedTransport`), whose connection pool
  dials through `CheckedBackend`, which resolves the host each time a connection is opened,
  refuses one that leads to a loopback, unspecified, or link-local address
  (`ForbiddenDestination`), and dials the addresses it checked, and the machine's trust
  store for every agent's TLS (`trusted_context`).

- `addresses.py` is the process's one address
  scrubber (`SCRUBBER`): it is told every agent address the process is given, takes each
  out of text in every form it can be written in, its path included, and cleans every log
  record through a record factory installed at startup. `TOKENS` is the process's one token
  scrubber, in two groups that never erase each other: the callers' (feature 009) and the
  agents' (feature 006). `scrub_about_agents` is what text about an agent goes through:
  addresses, a remote host by itself, and tokens.

- `agent_registry.py` is the
  `AgentRegistry`, which holds the instance's `AgentSet`: the links in use, of environment
  agents and of saved ones, each agent's approval choice, the agents' approval mode (feature
  010: an agent's tools run without approval only when the mode is `auto` and its choice
  allows it, `AgentSet.gated`), and the saved agents that are not in use. It refuses an entry that is invalid in itself at startup, tries every agent at once,
  warns about one it cannot use, makes a new set when the saved agents' revision moved, and
  closes a link once no set that is held has it. A saved agent's link is kept by its
  `link_key` and made with its token, decrypted when the link is made; a token that cannot
  be read, or that is a caller's, gives a link that reads the card and gives that reason
  (`withheld`).

- `a2a_tools.py` builds each agent's
  `handoff_to_<agent>` and `cancel_<agent>_task` tools over the send ledger, so a step that
  runs again never sends twice, checks that a task belongs to the agent the tool was built
  for, that the link is connected, that the call was proposed for the agent the tool
  sends to (`_proposed_for`), that the agents' approval mode is not `manual` now when the
  tool was built to run without approval and no person decided the call (feature 010), and,
  for a saved agent, that the agent as the store has it
  now still exists, still runs without approval when no person decided the call (a person
  decided it only when its row records an approve or an edit), and,
  when it was moved since the run's tools were built, that no other saved agent has the
  address the run started with
  (`_still_allowed`, the last thing awaited before the send's first write), and turns a
  reply into text. A hand-off writes a task's row only while the task is pending, and a
  reply that names a task another agent of the name has is treated as malformed, so a task
  stays with the agent it was given to.

- `delegation_worker.py` is the `DelegationWorker`: each poll it
  takes a context, claims pending tasks, checks or gives them up (none of a link that is
  `refused`, whose tasks still reach their maximum age), and starts a delivery for
  each ready outcome: a background run of `run_stream`, retried when it fails. The loop never waits for a delivery;
  `tick()` does, for the tests. While no usable model is active it starts no delivery, and what
  is ready waits.
