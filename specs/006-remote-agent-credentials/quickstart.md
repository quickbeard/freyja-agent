# Quickstart: Delegate Agents on Other Machines, with a Credential

This is the validation guide for the feature. Each section maps to a user story in [spec.md](spec.md). The settings are in [contracts/settings.md](contracts/settings.md), the API's changes in [contracts/agents-api.md](contracts/agents-api.md), and the entities in [data-model.md](data-model.md).

**The agent.** Every agent here is `tests/a2a_stub.py`, the suite's stand-in. This feature adds `--host` and `--token` to it (research R15):
- with `--token` it requires that bearer token on every request after its card, and says so on its card;
- it prints each request's path and whether an `Authorization` header came with it, and never the header's value.

**Remote without a second machine.** An address is remote when its host is not `localhost` or a loopback IP address, so this machine's own network address serves. Use an address on an interface other than loopback, here called `$HOST_IP`. A loopback address cannot be used, because the service refuses to connect to one for a remote agent (FR-005a).

Do not point these steps at an agent you would not hand work to: a hand-off that is approved here is really sent.

## Prerequisites

- Everything the [005 quickstart](../005-web-delegate-agents/quickstart.md) needs: Docker with Compose v2, `uv`, a model provider key in `.env` (or the stand-in model, `tests/llm_stub.py`, with the `call-tools` model id and the `handoff <agent>` keyword), Node and `pnpm` for the console, `curl` and `jq`.
- `FREYJA_SECRET_KEY` set in `.env` for section 3, as feature 004 documents.
- `HOST_IP=$(hostname -I | awk '{print $1}')`. It must not be empty or start with `127.`.

## Setup

```bash
uv sync
docker compose up -d postgres

# Terminal 1: the stand-in agent, asking for a token, on this machine's network address
uv run python -m tests.a2a_stub --http 9998 --host "$HOST_IP" --token sk-recognizable-key-0001
```

## 1. Hand work to an agent elsewhere (User Story 1)

1. Start the service with the agent's host allowed and its token given:

   ```bash
   FREYJA_A2A_AGENT_HOSTS="[\"$HOST_IP:9998\"]" \
   FREYJA_A2A_AGENTS="{\"stub\": {\"url\": \"http://$HOST_IP:9998\", \"token\": \"sk-recognizable-key-0001\"}}" \
   uv run --env-file .env freyja-api
   ```

   **Expected**:
   - The service starts and logs that agent `stub` is connected.
   - It logs a warning that `stub`'s token is sent over an address without encryption (FR-019). The warning holds neither the address nor the token.
2. `curl -s localhost:8000/tools | jq '.agents'`.

   **Expected**: `stub` is listed as reachable, with no address.
3. Start a thread and send a message that leads to a hand-off to `stub`. The run pauses for approval (the agent's own mode is Manual). Approve it.

   **Expected**:
   - The run ends with the stand-in's answer.
   - Terminal 1 shows the message request with an `Authorization` header present, and the card request without one.
4. Stop the service and start it again without `FREYJA_A2A_AGENT_HOSTS`.

   **Expected**: startup fails with an error that names `stub` and the rule, and neither the address nor the token.

## 2. The token goes to its agent and nowhere else (User Story 2)

1. Start the service as in section 1, with `"token": "sk-recognizable-other-0002"`, a token the stand-in refuses. Hand work to `stub` and approve.

   **Expected**:
   - The hand-off gives an error result saying the agent refused the credential, and the run goes on.
   - `GET /agents` shows `stub` unreachable with the reason "The agent refused the credential Freyja presented."
   - Terminal 1 shows one refused message request and no further requests for that task.
2. Start the stand-in again without `--token`, and the service as in section 1, still with a token. Hand work to `stub`.

   **Expected**:
   - The hand-off works.
   - Terminal 1 shows no `Authorization` header on any request.
   - In `GET /agents`, `stub` has `token_hint` `0001` and `credential` `none`.
3. Start the stand-in with `--token` and the service with no token for `stub`.

   **Expected**: `stub` is unreachable with the reason that it asks for a bearer token and none is configured. Terminal 1 shows only the card request.
4. Search the service's output for `sk-recognizable`.

   **Expected**: no match beyond the four-character hints in `GET /agents`.

## 3. Add a remote agent with its token from the console (User Story 3)

1. Start the stand-in with `--token sk-recognizable-key-0001`, and start the service with `FREYJA_A2A_AGENT_HOSTS="[\"$HOST_IP:9998\"]"`, no `FREYJA_A2A_AGENTS`, and `FREYJA_SECRET_KEY` set. Start the console: `cd web && pnpm dev`.
2. In the Agents section, add `stub` at `http://$HOST_IP:9998` with the token.

   **Expected**:
   - The console first asks to confirm that the token will be sent where others on the network path can read it.
   - After confirming, the card says the agent asks for a token and shows "Token ends in 0001".
   - Nothing typed is shown again when the form is reopened.
3. Hand work to `stub` from the Tasks section and approve it.

   **Expected**: it reaches the stand-in, which shows the header present.
4. Change the token to `sk-recognizable-other-0002`, and hand work to it again.

   **Expected**:
   - An error result.
   - The card says the agent refused the credential.
5. Change the token back.

   **Expected**: hand-offs work again.
6. Start a second stand-in, `uv run python -m tests.a2a_stub --http 9999 --host "$HOST_IP" --token sk-recognizable-key-0001`, and change the address's port to `9999`.

   **Expected**: the address is refused as not at an agent host, and nothing changes.
7. Add `$HOST_IP:9999` to the agent hosts, restart, and move the agent there without typing a token.

   **Expected**:
   - The confirmation says the stored token will be discarded.
   - Once confirmed, the move is refused: the agent asks for a bearer token and none would be configured. Nothing changes.
8. Move it again, typing `sk-recognizable-key-0001`.

   **Expected**: the move is saved, and the card shows "Token ends in 0001".
9. Restart the service.

   **Expected**: the agent and its token, or the lack of one, are as they were.
10. Stop the service, change `FREYJA_SECRET_KEY`, and start it.

   **Expected**:
   - It starts.
   - The agent is unreachable with the reason that its stored token cannot be read.
   - The form offers to enter it again.
11. Remove the token from the form.

    **Expected**: the confirmation says an agent that asks for a token cannot be used without one.

## 4. Tokens and remote hosts stay where they belong (User Story 4)

1. With section 3's agent working, run a task in the Tasks section that hands work to it, one that pauses, and one that fails because the token is refused.
2. Search everything that left the service for the token and for `$HOST_IP`:
   - the service's log;
   - `GET /threads` and each thread's state;
   - the run streams the console read;
   - with telemetry on, what reached the collector.

   **Expected**:
   - No token beyond its last four characters, and those only in `GET /agents`.
   - `$HOST_IP` only in `url` of the saved agent in `GET /agents`.

The automated form of this section is `tests/test_agent_tokens_nowhere.py` and the extended proofs (plan, Requirement to test map).

## Cleanup

Stop the stand-in, the service, and the console. Remove the saved agent from the Agents section, or drop the check database.
