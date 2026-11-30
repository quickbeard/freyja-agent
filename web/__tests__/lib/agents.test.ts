import { describe, expect, it } from "vitest";
import { stubFetch } from "@/__tests__/testing";
import {
  AGENTS_KEY,
  type Agent,
  type AgentCheck,
  type AgentList,
  addAgent,
  agentInWords,
  agentMode,
  approvalOf,
  CREDENTIAL_UNREADABLE,
  changeAgent,
  checkAgent,
  downAgents,
  listAgents,
  removeAgent,
  samePlace,
  sendsInClear,
  setAgentsMode,
  tokenUnreadable,
} from "@/lib/agents";
import { ApiError, isGone } from "@/lib/api";

const HELLO: Agent = {
  id: "env.hello",
  name: "hello",
  source: "environment",
  approval: "none",
  url: null,
  version: null,
  state: "reachable",
  checked_at: "2026-11-19T09:00:00Z",
  reason: null,
  card: {
    name: "Hello World Agent",
    description: "Just a hello world agent",
    version: "1.0.0",
    skills: [],
    cut: false,
  },
  pending_tasks: 0,
  created_at: null,
  updated_at: null,
};

function agent(changes: Partial<Agent>): Agent {
  return { ...HELLO, ...changes };
}

const LIST: AgentList = {
  agents: [HELLO],
  mode: "auto",
  limit: 20,
  unusable: 0,
};

describe("listAgents", () => {
  it("asks for the agents and returns the list", async () => {
    const fetchStub = stubFetch({ json: LIST });
    expect(await listAgents()).toEqual(LIST);
    expect(fetchStub.mock.calls[0][0]).toBe("/api/agents");
    expect(AGENTS_KEY).toBe("/agents");
  });

  it("surfaces a refusal with the service's reason", async () => {
    stubFetch({
      status: 500,
      json: {
        detail: {
          code: "internal",
          message: "The saved agents could not be read.",
        },
      },
    });
    const refused = await listAgents().catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).code).toBe("internal");
    expect((refused as ApiError).message).toBe(
      "The saved agents could not be read.",
    );
  });

  it("surfaces a service that cannot be reached", async () => {
    stubFetch({ fails: "Failed to fetch" });
    const failed = await listAgents().catch((error: unknown) => error);
    expect(failed).toBeInstanceOf(ApiError);
    expect((failed as ApiError).code).toBe("unreachable");
  });
});

describe("downAgents", () => {
  it("gives the agents that cannot be handed work now", () => {
    const unreachable = agent({ id: "a", name: "a", state: "unreachable" });
    const notInUse = agent({ id: "b", name: "b", state: "not_in_use" });
    const list: AgentList = {
      agents: [
        HELLO,
        unreachable,
        agent({ id: "c", name: "c", state: "not_tried" }),
        notInUse,
      ],
      mode: "auto",
      limit: 20,
      unusable: 2,
    };
    expect(downAgents(list)).toEqual([unreachable, notInUse]);
  });

  it("gives none when every agent is reachable or not tried yet", () => {
    const list: AgentList = {
      agents: [HELLO, agent({ id: "c", name: "c", state: "not_tried" })],
      mode: "auto",
      limit: 20,
      unusable: 0,
    };
    expect(downAgents(list)).toEqual([]);
    expect(
      downAgents({ agents: [], mode: "auto", limit: 20, unusable: 0 }),
    ).toEqual([]);
  });
});

describe("agentInWords", () => {
  it("words a saved agent as a confirmation shows it", () => {
    const shown = {
      name: "stub",
      url: "http://127.0.0.1:9998",
      approval: "none",
      state: "not_tried",
      pending_tasks: 1,
    } as Agent;
    expect(agentInWords(shown)).toBe(
      "stub, at http://127.0.0.1:9998, runs without approval, not tried yet, 1 pending task.",
    );
    expect(
      agentInWords({
        ...shown,
        approval: "required",
        state: "not_in_use",
        pending_tasks: 0,
      }),
    ).toBe(
      "stub, at http://127.0.0.1:9998, requires approval, not in use, 0 pending tasks.",
    );
  });
});

describe("addAgent", () => {
  const ADDRESS = "http://localhost:9998/agents/recognizable-stub";
  const STUB = agent({
    id: "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d",
    name: "stub",
    source: "saved",
    approval: "required",
    url: ADDRESS,
    version: 1,
  });

  it("posts the name and the address as JSON and returns the agent", async () => {
    const fetchStub = stubFetch({ status: 201, json: STUB });
    expect(await addAgent({ name: "stub", url: ADDRESS })).toEqual(STUB);

    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    expect(path).toBe("/api/agents");
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get("content-type")).toBe(
      "application/json",
    );
    // The two values and nothing else: the service chooses the approval.
    expect(JSON.parse(String(init?.body))).toEqual({
      name: "stub",
      url: ADDRESS,
    });
  });

  it("sends the address in the body, and in no path or query", async () => {
    const fetchStub = stubFetch({ status: 201, json: STUB });
    await addAgent({ name: "stub", url: ADDRESS });

    for (const [path] of fetchStub.mock.calls) {
      const asked = decodeURIComponent(String(path));
      expect(asked).not.toContain("?");
      expect(asked).not.toContain("9998");
      expect(asked).not.toContain("recognizable-stub");
    }
    expect(String(fetchStub.mock.calls[0][1]?.body)).toContain(ADDRESS);
  });

  it("sends nothing but the two values, whatever else it is handed", async () => {
    const fetchStub = stubFetch({ status: 201, json: STUB });
    const more = { name: "stub", url: ADDRESS, id: "x", version: 4 };
    await addAgent(more);
    expect(JSON.parse(String(fetchStub.mock.calls[0][1]?.body))).toEqual({
      name: "stub",
      url: ADDRESS,
    });
  });

  // Part 4 (T084): the approval choice.

  it("says nothing about approval when the agent is to require it, which is what the service chooses by itself", async () => {
    const fetchStub = stubFetch({ status: 201, json: STUB });
    await addAgent({ name: "stub", url: ADDRESS, approval: "required" });
    expect(JSON.parse(String(fetchStub.mock.calls[0][1]?.body))).toEqual({
      name: "stub",
      url: ADDRESS,
    });
  });

  it("sends the choice to run without approval with the two values", async () => {
    const free = { ...STUB, approval: "none" as const };
    const fetchStub = stubFetch({ status: 201, json: free });
    expect(
      await addAgent({ name: "stub", url: ADDRESS, approval: "none" }),
    ).toEqual(free);
    expect(fetchStub).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(fetchStub.mock.calls[0][1]?.body))).toEqual({
      name: "stub",
      url: ADDRESS,
      approval: "none",
    });
  });

  it("surfaces a refusal with the service's code and sentence", async () => {
    stubFetch({
      status: 409,
      json: {
        detail: {
          code: "agent_unusable",
          reason: "no_answer",
          message: "Nothing answered at the address.",
        },
      },
    });
    const refused = await addAgent({ name: "stub", url: ADDRESS }).catch(
      (error: unknown) => error,
    );
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).code).toBe("agent_unusable");
    expect((refused as ApiError).message).toBe(
      "Nothing answered at the address.",
    );
  });

  it("surfaces a request that got no answer as unreachable", async () => {
    stubFetch({ fails: "Failed to fetch" });
    const failed = await addAgent({ name: "stub", url: ADDRESS }).catch(
      (error: unknown) => error,
    );
    expect((failed as ApiError).code).toBe("unreachable");
  });
});

describe("checkAgent", () => {
  const SAVED = "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d";
  const USABLE: AgentCheck = {
    usable: true,
    reason: null,
    message: null,
    checked_at: "2026-11-19T10:00:00Z",
    recorded: true,
    card_changed: false,
  };

  it("posts to the agent's check with no body and returns the result", async () => {
    const fetchStub = stubFetch({ json: USABLE });
    expect(await checkAgent(SAVED)).toEqual(USABLE);

    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    expect(path).toBe(`/api/agents/${SAVED}/check`);
    expect(init?.method).toBe("POST");
    // Nothing is sent with it: the agent is named by the path alone.
    expect(init?.body).toBeUndefined();
    expect(init?.headers).toBeUndefined();
  });

  it("names an environment agent by its id in the path", async () => {
    const fetchStub = stubFetch({ json: USABLE });
    await checkAgent("env.hello");
    expect(fetchStub.mock.calls[0][0]).toBe("/api/agents/env.hello/check");
  });

  it("keeps an id that is no id inside its one place in the path", async () => {
    const fetchStub = stubFetch({ json: USABLE });
    await checkAgent("../llm/test?x=1");
    expect(fetchStub.mock.calls[0][0]).toBe(
      "/api/agents/..%2Fllm%2Ftest%3Fx%3D1/check",
    );
  });

  it("returns a result that says why the agent cannot be used", async () => {
    const unusable: AgentCheck = {
      ...USABLE,
      usable: false,
      reason: "no_answer",
      message: "Nothing answered at the address.",
    };
    stubFetch({ json: unusable });
    expect(await checkAgent(SAVED)).toEqual(unusable);
  });

  it("surfaces a refusal with the service's code and sentence", async () => {
    const message =
      "This agent is already being checked. Wait for that check to end.";
    stubFetch({
      status: 409,
      json: { detail: { code: "check_busy", message } },
    });
    const refused = await checkAgent(SAVED).catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).code).toBe("check_busy");
    expect((refused as ApiError).message).toBe(message);
    expect(isGone(refused)).toBe(false);
  });

  it("says an agent is gone when the service knows no agent with the id", async () => {
    stubFetch({
      status: 404,
      json: {
        detail: {
          code: "agent_not_found",
          message: "There is no agent with this id.",
        },
      },
    });
    const refused = await checkAgent(SAVED).catch((error: unknown) => error);
    expect((refused as ApiError).message).toBe(
      "There is no agent with this id.",
    );
    expect(isGone(refused)).toBe(true);
  });
});

describe("changeAgent", () => {
  const SAVED = "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d";
  const CHANGED = {
    agent: agent({
      id: SAVED,
      name: "stub",
      source: "saved",
      approval: "none",
      url: "http://127.0.0.1:9998",
      version: 4,
    }),
    given_up: 0,
  };

  it.each([
    "required",
    "none",
  ] as const)("sends a PATCH to the agent with exactly the version and the choice it was given: %s", async (approval) => {
    const fetchStub = stubFetch({ json: CHANGED });
    expect(await changeAgent(SAVED, { version: 3, approval })).toEqual(CHANGED);

    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    expect(path).toBe(`/api/agents/${SAVED}`);
    expect(init?.method).toBe("PATCH");
    expect(new Headers(init?.headers).get("content-type")).toBe(
      "application/json",
    );
    expect(JSON.parse(String(init?.body))).toEqual({ version: 3, approval });
  });

  it("sends nothing it was not given, and nothing else it is handed", async () => {
    const fetchStub = stubFetch({ json: CHANGED });
    await changeAgent(SAVED, { version: 3 });
    expect(JSON.parse(String(fetchStub.mock.calls[0][1]?.body))).toEqual({
      version: 3,
    });

    const more = { version: 3, approval: "none" as const, name: "other" };
    await changeAgent(SAVED, more);
    expect(JSON.parse(String(fetchStub.mock.calls[1][1]?.body))).toEqual({
      version: 3,
      approval: "none",
    });
  });

  it("keeps an id that is no id inside its one place in the path", async () => {
    const fetchStub = stubFetch({ json: CHANGED });
    await changeAgent("a/b?c", { version: 1, approval: "none" });
    expect(fetchStub.mock.calls[0][0]).toBe("/api/agents/a%2Fb%3Fc");
  });

  it.each([
    [
      409,
      "agent_changed",
      "The agent was changed since this page read it. Nothing was changed.",
    ],
    [
      409,
      "agent_read_only",
      "An agent named in the environment cannot be changed here.",
    ],
  ])("surfaces a refusal with the service's code and sentence: %s %s", async (status, code, message) => {
    stubFetch({ status, json: { detail: { code, message } } });
    const refused = await changeAgent(SAVED, {
      version: 3,
      approval: "none",
    }).catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).code).toBe(code);
    expect((refused as ApiError).message).toBe(message);
    expect(isGone(refused)).toBe(false);
  });

  it("says an agent is gone when the service knows no agent with the id", async () => {
    stubFetch({
      status: 404,
      json: {
        detail: {
          code: "agent_not_found",
          message: "There is no agent with this id.",
        },
      },
    });
    const refused = await changeAgent(SAVED, {
      version: 3,
      approval: "none",
    }).catch((error: unknown) => error);
    expect(isGone(refused)).toBe(true);
  });

  it("surfaces a request that got no answer as unreachable", async () => {
    stubFetch({ fails: "Failed to fetch" });
    const failed = await changeAgent(SAVED, {
      version: 3,
      approval: "none",
    }).catch((error: unknown) => error);
    expect((failed as ApiError).code).toBe("unreachable");
  });
});

// Part 5 (T099): moving a saved agent, and removing one.

describe("changeAgent, with an address", () => {
  const SAVED = "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d";
  const MOVED_TO = "http://127.0.0.1:9996/agents/recognizable-other";
  const MOVED = {
    agent: agent({
      id: SAVED,
      name: "stub",
      source: "saved",
      url: MOVED_TO,
      version: 4,
    }),
    given_up: 2,
  };

  it("sends the address in the body, with the version and nothing else, and hands back how many tasks were given up", async () => {
    const fetchStub = stubFetch({ json: MOVED });
    expect(await changeAgent(SAVED, { version: 3, url: MOVED_TO })).toEqual(
      MOVED,
    );

    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    // The address travels in the body and in no path or query.
    expect(path).toBe(`/api/agents/${SAVED}`);
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({
      version: 3,
      url: MOVED_TO,
    });
  });

  it("sends an address and an approval choice in one request when given both", async () => {
    const fetchStub = stubFetch({ json: MOVED });
    await changeAgent(SAVED, { version: 3, url: MOVED_TO, approval: "none" });
    expect(fetchStub).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(fetchStub.mock.calls[0][1]?.body))).toEqual({
      version: 3,
      url: MOVED_TO,
      approval: "none",
    });
  });

  it.each([
    ["address_taken", "Another saved agent is at this address."],
    ["agent_unusable", "Nothing answered at the address."],
    [
      "check_busy",
      "Four card reads are under way on this instance. Wait for one to end.",
    ],
  ])("surfaces a refused move with the service's code and sentence: %s", async (code, message) => {
    stubFetch({ status: 409, json: { detail: { code, message } } });
    const refused = await changeAgent(SAVED, {
      version: 3,
      url: MOVED_TO,
    }).catch((error: unknown) => error);
    expect((refused as ApiError).code).toBe(code);
    expect((refused as ApiError).message).toBe(message);
  });
});

describe("removeAgent", () => {
  const SAVED = "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d";

  it.each([
    0, 1, 3,
  ])("sends a DELETE with the version as a query and no body, and returns how many tasks were given up: %i", async (givenUp) => {
    const fetchStub = stubFetch({ json: { given_up: givenUp } });
    expect(await removeAgent(SAVED, 4)).toBe(givenUp);

    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    expect(path).toBe(`/api/agents/${SAVED}?version=4`);
    expect(init?.method).toBe("DELETE");
    expect(init?.body).toBeUndefined();
    expect(init?.headers).toBeUndefined();
  });

  it("keeps an id that is no id inside its one place in the path", async () => {
    const fetchStub = stubFetch({ json: { given_up: 0 } });
    await removeAgent("a/b?c", 1);
    expect(fetchStub.mock.calls[0][0]).toBe("/api/agents/a%2Fb%3Fc?version=1");
  });

  it.each([
    [
      409,
      "agent_changed",
      "The agent was changed since this page read it. Nothing was changed.",
    ],
    [
      409,
      "agent_read_only",
      "An agent named in the environment cannot be removed here.",
    ],
  ])("surfaces a refusal with the service's code and sentence: %s %s", async (status, code, message) => {
    stubFetch({ status, json: { detail: { code, message } } });
    const refused = await removeAgent(SAVED, 4).catch(
      (error: unknown) => error,
    );
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).code).toBe(code);
    expect((refused as ApiError).message).toBe(message);
    expect(isGone(refused)).toBe(false);
  });

  it("says an agent is gone when the service knows no agent with the id", async () => {
    stubFetch({
      status: 404,
      json: {
        detail: {
          code: "agent_not_found",
          message: "There is no agent with this id.",
        },
      },
    });
    const refused = await removeAgent(SAVED, 4).catch(
      (error: unknown) => error,
    );
    expect(isGone(refused)).toBe(true);
  });

  it("surfaces a request that got no answer as unreachable", async () => {
    stubFetch({ fails: "Failed to fetch" });
    const failed = await removeAgent(SAVED, 4).catch((error: unknown) => error);
    expect((failed as ApiError).code).toBe("unreachable");
  });
});

// Feature 010: the agents' approval mode, and an agent's own mode in the console's words.

describe("setAgentsMode", () => {
  it.each([
    "manual",
    "auto",
  ] as const)("sends a PUT with the mode alone and returns the mode kept: %s", async (mode) => {
    const fetchStub = stubFetch({ json: { mode } });
    expect(await setAgentsMode(mode)).toBe(mode);
    expect(fetchStub).toHaveBeenCalledTimes(1);
    const [path, init] = fetchStub.mock.calls[0];
    expect(path).toBe("/api/agents/mode");
    expect(init?.method).toBe("PUT");
    expect(JSON.parse(String(init?.body))).toEqual({ mode });
  });

  it("throws the service's refusal", async () => {
    stubFetch({
      status: 403,
      json: { detail: { code: "other_origin", message: "Refused." } },
    });
    await expect(setAgentsMode("auto")).rejects.toBeInstanceOf(ApiError);
  });
});

describe("agentMode and approvalOf", () => {
  it("name the approval choice Manual or Auto, and back", () => {
    expect(agentMode("required")).toBe("manual");
    expect(agentMode("none")).toBe("auto");
    expect(approvalOf("manual")).toBe("required");
    expect(approvalOf("auto")).toBe("none");
  });
});

// Feature 006, request 4 (T064): a saved agent's token.

describe("tokens", () => {
  const SAVED = "7c9e6679f0a54b3e8d2a1f4b6c8e0a2d";
  const REMOTE = "http://remote-agents.example:9443/a2a";
  const KEY = "sk-recognizable-key-0001";
  const NEW_KEY = "sk-recognizable-other-0002";
  const WITH_TOKEN = agent({
    id: SAVED,
    name: "stub",
    source: "saved",
    approval: "required",
    url: REMOTE,
    version: 1,
    token_hint: "0001",
    credential: "bearer",
  });

  function body(fetchStub: ReturnType<typeof stubFetch>, call = 0) {
    return JSON.parse(String(fetchStub.mock.calls[call][1]?.body));
  }

  it("adds an agent with its token in the body, and in no path or query", async () => {
    const fetchStub = stubFetch({ status: 201, json: WITH_TOKEN });
    expect(await addAgent({ name: "stub", url: REMOTE, token: KEY })).toEqual(
      WITH_TOKEN,
    );
    expect(body(fetchStub)).toEqual({ name: "stub", url: REMOTE, token: KEY });
    expect(decodeURIComponent(String(fetchStub.mock.calls[0][0]))).toBe(
      "/api/agents",
    );
  });

  it("adds an agent with no token field when none is given", async () => {
    const fetchStub = stubFetch({ status: 201, json: WITH_TOKEN });
    await addAgent({ name: "stub", url: REMOTE, approval: "none" });
    expect(body(fetchStub)).toEqual({
      name: "stub",
      url: REMOTE,
      approval: "none",
    });
  });

  it("changes a token with a string, removes it with null, and keeps it when left out", async () => {
    const answer = { agent: WITH_TOKEN, given_up: 0 };
    const fetchStub = stubFetch({ json: answer });
    await changeAgent(SAVED, { version: 1, token: NEW_KEY });
    await changeAgent(SAVED, { version: 2, token: null });
    await changeAgent(SAVED, { version: 3, url: REMOTE });

    expect(body(fetchStub, 0)).toEqual({ version: 1, token: NEW_KEY });
    // null travels as null: it is what removes the token.
    expect(String(fetchStub.mock.calls[1][1]?.body)).toBe(
      '{"version":2,"token":null}',
    );
    expect(body(fetchStub, 2)).toEqual({ version: 3, url: REMOTE });
    expect("token" in body(fetchStub, 2)).toBe(false);
    for (const [path] of fetchStub.mock.calls) {
      expect(decodeURIComponent(String(path))).toBe(`/api/agents/${SAVED}`);
    }
  });

  it.each([
    [
      409,
      "secret_not_configured",
      "A token cannot be stored: FREYJA_SECRET_KEY is not set.",
    ],
    [
      409,
      "token_not_allowed",
      "The token is one this deployment accepts from a caller; enter another.",
    ],
  ])("surfaces a refused token with the service's code and sentence: %s %s", async (status, code, message) => {
    stubFetch({ status, json: { detail: { code, message } } });
    const refused = await changeAgent(SAVED, {
      version: 1,
      token: KEY,
    }).catch((error: unknown) => error);
    expect((refused as ApiError).code).toBe(code);
    expect((refused as ApiError).message).toBe(message);
    expect((refused as ApiError).message).not.toContain(KEY);
  });

  it("surfaces a malformed token as a refused value at the token field", async () => {
    stubFetch({
      status: 422,
      json: {
        detail: [
          {
            type: "agent_token",
            loc: ["body", "token"],
            msg: "The token must be 16 to 4,096 visible ASCII characters, with no space.",
          },
        ],
      },
    });
    const refused = await addAgent({
      name: "stub",
      url: REMOTE,
      token: "short",
    }).catch((error: unknown) => error);
    expect((refused as ApiError).code).toBe("invalid");
    expect((refused as ApiError).fields).toEqual([
      {
        field: "token",
        message:
          "The token must be 16 to 4,096 visible ASCII characters, with no space.",
      },
    ]);
  });

  it("tells an agent whose stored token cannot be read by the service's one sentence", () => {
    expect(
      tokenUnreadable(
        agent({ state: "unreachable", reason: CREDENTIAL_UNREADABLE }),
      ),
    ).toBe(true);
    expect(
      tokenUnreadable(
        agent({
          state: "unreachable",
          reason:
            "The agent asks for a bearer token, and none is configured for it.",
        }),
      ),
    ).toBe(false);
    expect(tokenUnreadable(agent({ reason: null }))).toBe(false);
  });

  it.each([
    ["http://remote-agents.example:9443", true],
    ["http://REMOTE-agents.example.:9443/a2a", true],
    ["http://10.0.4.7:9000", true],
    ["http://[2001:db8::7]:9000", true],
    ["https://remote-agents.example:9443", false],
    ["http://localhost:9998", false],
    ["http://localhost.:9998", false],
    ["http://127.0.0.1:9998", false],
    ["http://127.4.5.6:9998", false],
    ["http://[::1]:9998", false],
    ["http://[::ffff:127.0.0.1]:9998", false],
    ["not an address", false],
  ])("says whether a token sent to %s goes in clear: %s", (address, clear) => {
    expect(sendsInClear(address)).toBe(clear);
  });

  it.each([
    [REMOTE, "http://remote-agents.example:9443/other", true],
    [REMOTE, "http://REMOTE-agents.example.:9443", true],
    [
      "http://remote-agents.example/a",
      "http://remote-agents.example:80/b",
      true,
    ],
    ["http://[2001:db8:0::7]:9000", "http://[2001:db8::7]:9000/x", true],
    [REMOTE, "https://remote-agents.example:9443/a2a", false],
    [REMOTE, "http://remote-agents.example:9444/a2a", false],
    [REMOTE, "http://other-agents.example:9443/a2a", false],
    [REMOTE, "not an address", false],
  ])("says whether %s and %s are one place for a token: %s", (one, other, same) => {
    expect(samePlace(one, other)).toBe(same);
  });
});
