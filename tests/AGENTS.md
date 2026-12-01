# `tests/`

The suite's fixtures, fakes, stubs, and stand-ins, and where a feature's tests are. The
commands, the conventions, and the map of the other directories are in the `AGENTS.md` at the
root of the repository.

- `conftest.py` supplies the required environment and the in-memory
  runtime fixtures, so no `.env` is needed; `make_mcp_app` assembles an app the production way
  with stub tool servers, `make_a2a_app` with stand-in agents, `make_llm_app` with LLM
  profiles and a model factory, and `make_a2a_server_app` with feature 009 on, one stand-in
  agent, and a received-task store a second app can share (`again`), with helpers to accept
  a caller's message through `ReceivedTasks` and read its run to the end.

- `fakes.py` holds the scripted chat model, a labelled one that
  can hold a call open, and the test model factory;

- `nowhere.py` what the proofs
  that no key, token, and agent address gets out share, and, for feature 006, the one drive
  of every route of the Agents section and every kind of run with a token-holding agent of
  each kind beside a named caller (`drive_everything`), and the two log levels each proof
  runs at (`LEVELS`, `logging_at`);

- `llm_stub.py` the stand-in model
  endpoint, OpenAI-compatible, which the suite reaches through the real client, and whose
  model id `call-tools` asks for tools, so that the Tasks section can be tried by hand
  without a provider's key;

- `mcp_stub.py` the stub MCP server, which
  records every call it
  receives;

- `a2a_stub.py` the stand-in A2A agent, built with the SDK's server classes, which
  records every message and cancel and behaves by a keyword at the start of the message, and
  which, for feature 008, sends `working_text` with every task's first working status, has a
  held task send a working status with the text a test reports (`report`, which returns once
  the status is stored), and reports "Step k of n" for `steps <n> <seconds>`, and, for
  feature 009, keeps the hand-over count each message and cancel carried (`hops`,
  `cancel_hops`) and, served by hand, writes it with each message; for feature 006 it can require a
  bearer token (`token`, and `card_token` for its card too), recording each request's path and
  whether it carried the header and the right token (`record.headers`, `record.authorized`),
  redirect its JSON-RPC route (`redirect_rpc_to`), name another place on its card
  (`card_host`, `card_scheme`), and repeat the token it was sent (`repeat_token`), and require a token its card does not
  declare (`declare_token=False`); a card
  may ask for an API key instead of a bearer token (`stub_card(security_kind="api_key")`);
  served by hand it takes `--host` and `--token`;

- `asgi_stream.py` the httpx transport that runs a stand-in in the test process and streams
  its replies as they are sent;

- `unattended_helpers.py` what the tests of the console's runs
  share (a tool step a test holds open, a stream read in a thread of its own);

- `test_a2a_progress.py` the tests of feature 008, the progress of pending agent tasks, in
  eight parts, from what counts as progress to the stream of an agent that does not stream;

- `test_agents_mode.py` the tests of feature 010, the agents' approval mode, from the set's
  rule to a run in progress that Manual holds at once;

- `a2a_caller.py` the stand-in caller of feature 009, the SDK's own client behind a small
  class and a command, as another agent would call Freyja;

- `a2a_requests.py` the requests
  the feature's tests make to the A2A routes, with the stand-in caller and without it;

- `fakes.py`'s `StreamingChatModel` streams a reply in pieces and can hold between two; the
  feature's tests are
  `test_a2a_server_*.py` and `test_received_tasks.py`, with
  `integration/test_received_tasks_postgres.py` for the store on Postgres;

- `telemetry_capture.py` is telemetry that keeps what it records in memory (`Captured`),
  built through the seam of `runtime/telemetry.py`; the tests of feature 011 are
  `test_telemetry.py`, telemetry off and on, runs, calls, and who made a model call,
  `test_telemetry_requests.py`, the requests and a run under its request,
  `test_telemetry_waiting.py`, the work that waits, and `test_telemetry_nowhere.py`, the
  proof that none of it is content;

- the tests of feature 006, agents on other machines with a credential, are
  `test_agent_hosts.py`, the agent hosts, `test_agent_transport.py`, where a connection may
  go and the machine's trust, `test_agents_remote.py`, remote agents through the routes and
  the registry, `test_agent_credentials.py`, what a card asks for,
  `test_agent_credentials_wire.py`, when and where a token is sent, `test_agent_refusals.py`,
  a refused token and each fixed reason, `test_agent_tokens_api.py`, saved agents' tokens
  through the routes, and `test_agent_tokens_nowhere.py`, the proof that no token gets out;

- `integration/` holds the Postgres tests, skipped unless
  `FREYJA_TEST_DATABASE_URI` is set.
