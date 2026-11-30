# Contracts of feature 006

- [settings.md](settings.md): the new `FREYJA_A2A_AGENT_HOSTS`, and the token of an entry of `FREYJA_A2A_AGENTS`.
- [agents-api.md](agents-api.md): what changes in the Agents routes of feature 005, its new refusals, the new fields of an agent, and the fixed reasons with their sentences. These go into [`../../005-web-delegate-agents/contracts/openapi.yaml`](../../005-web-delegate-agents/contracts/openapi.yaml), marked "Added by feature 006", when the routes are built. That file is the one `tests/test_agents_address_nowhere.py` holds the routes to.

What changes for an agent on the other side of the link is in [agents-api.md](agents-api.md), "Error results in a run". The headers it is sent are described in [research.md](../research.md) R6:
- `Authorization: Bearer <token>` on every request after the card, and only when its card asks for a bearer token;
- none on the request for the card.

How an agent checks a token is that agent's own work (spec, Assumptions).

The run stream (`specs/001-thread-runs-api/contracts/sse-events.md`) and the catalog (`GET /tools`) do not change shape.
