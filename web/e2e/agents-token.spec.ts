import { expect, type Page, test } from "@playwright/test";
import { CREDENTIAL_UNREADABLE as CONSOLE_UNREADABLE } from "../lib/agents";
import {
  AgentService,
  AUTH_REQUIRED,
  agentList,
  answerAgents,
  CREDENTIAL_IS_CALLERS,
  CREDENTIAL_MISSING,
  CREDENTIAL_REFUSED,
  CREDENTIAL_UNREADABLE,
  card,
  environmentAgent,
  KEY,
  NEW_KEY,
  REMOTE_HOST,
  SECRET_NOT_CONFIGURED,
  savedAgent,
  TOKEN_NOT_ALLOWED,
  TOKEN_RULE,
} from "./api";

// Feature 006, User Story 3 (T074): a saved agent's token in the console, and what the
// Agents section shows of every agent's token (User Stories 1, 2, and 4).

const REMOTE = `http://${REMOTE_HOST}/a2a`;
const SECURE = `https://${REMOTE_HOST}/a2a`;
const STUB_ID = "0123456789abcdef0123456789abcdef";
const IN_CLEAR =
  "its token will be sent where others on the network path can read it";

const addForm = (page: Page) =>
  page.getByRole("dialog", { name: "Add an agent" });
const editForm = (page: Page, name = "stub") =>
  page.getByRole("dialog", { name: `Edit ${name}` });
const field = (page: Page, label: string) =>
  page.getByRole("dialog").getByLabel(label, { exact: true });
const asks = (page: Page) =>
  page.getByRole("dialog").getByRole("note", { name: "Confirmation" });
const press = (page: Page, name: string) =>
  page.getByRole("dialog").getByRole("button", { name, exact: true }).click();

async function openEdit(page: Page, name = "stub") {
  await card(page, name).getByRole("button", { name: "Edit" }).click();
  await expect(editForm(page, name)).toBeVisible();
}

/** That the form says `sentence` at this field, and marks the field as refused. */
async function expectRefusedAt(page: Page, label: string, sentence: string) {
  const input = field(page, label);
  await expect(input).toHaveAttribute("aria-invalid", "true");
  const described = (await input.getAttribute("aria-describedby")) ?? "";
  const refusal = described.split(" ").at(-1) ?? "";
  expect(refusal).not.toBe("");
  await expect(page.locator(`[id="${refusal}"]`)).toHaveText(sentence);
}

/**
 * That nothing of the page holds a whole token (User Story 4): no text, no markup, no field's
 * value, no address, and nothing the page stored in the browser. Its last four characters,
 * the hint, may be shown.
 */
async function expectNoToken(page: Page) {
  const held = await page.evaluate(() => {
    const values = [...document.querySelectorAll("input, textarea")].map(
      (one) => (one as HTMLInputElement).value,
    );
    const stored: string[] = [];
    for (const storage of [localStorage, sessionStorage]) {
      for (let at = 0; at < storage.length; at += 1) {
        const key = storage.key(at) ?? "";
        stored.push(key, storage.getItem(key) ?? "");
      }
    }
    return [
      document.documentElement.outerHTML,
      document.body.innerText,
      document.title,
      location.href,
      ...values,
      ...stored,
    ];
  });
  for (const text of held) {
    expect(text).not.toContain(KEY);
    expect(text).not.toContain(NEW_KEY);
  }
}

test("the console's sentence for an unreadable token is the service's", () => {
  expect(CONSOLE_UNREADABLE).toBe(CREDENTIAL_UNREADABLE);
});

test("adding a remote agent with a token asks first that it goes in clear, and its card shows the hint and that it asks for a token", async ({
  page,
}) => {
  const service = await new AgentService()
    .listsHost(REMOTE_HOST)
    .asksForToken(REMOTE_HOST)
    .serve(page);
  await page.goto("/agents");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(addForm(page)).toBeVisible();

  const token = field(page, "Token");
  await expect(token).toHaveAttribute("type", "password");
  await expect(token).toHaveAttribute("autocomplete", "off");
  await expect(token).toHaveValue("");

  await field(page, "Name").fill("stub");
  await field(page, "Address").fill(REMOTE);
  await token.fill(KEY);
  await press(page, "Save");

  // Nothing is sent before the operator confirms that the token travels in clear.
  await expect(asks(page)).toContainText(IN_CLEAR);
  expect(service.changes).toEqual([]);
  await press(page, "Confirm");
  await expect(addForm(page)).toBeHidden();

  const shown = card(page, "stub");
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();
  await expect(shown.getByText("Asks for a token")).toBeVisible();
  expect(service.changes).toEqual([
    {
      method: "POST",
      path: "/agents",
      body: { name: "stub", url: REMOTE, token: KEY },
    },
  ]);
  expect(service.tokenOf("stub")).toBe(KEY);
  await expectNoToken(page);

  // Nothing typed is shown again when the form is opened again.
  await openEdit(page);
  await expect(field(page, "Token")).toHaveValue("");
  await expect(field(page, "Token")).toHaveAttribute(
    "placeholder",
    "Leave empty to keep the stored token",
  );
  await expect(editForm(page)).toContainText(
    "A token is stored, ending in 0001.",
  );
  await expectNoToken(page);
});

test("adding an agent whose card asks for a token without one is refused in the service's words", async ({
  page,
}) => {
  const service = await new AgentService()
    .listsHost(REMOTE_HOST)
    .asksForToken(REMOTE_HOST)
    .serve(page);
  await page.goto("/agents");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await field(page, "Name").fill("stub");
  await field(page, "Address").fill(SECURE);
  await press(page, "Save");

  // https: nothing travels in clear, so nothing is asked.
  await expect(addForm(page).getByRole("alert")).toHaveText(CREDENTIAL_MISSING);
  expect(service.agents).toEqual([]);
});

test("a token is replaced, and then removed behind a confirmation that says the agent cannot be used without one", async ({
  page,
}) => {
  const service = await new AgentService(
    savedAgent("stub", { url: SECURE, credential: "bearer" }),
  )
    .withToken("stub", KEY)
    .listsHost(REMOTE_HOST)
    .asksForToken(REMOTE_HOST)
    .serve(page);
  await page.goto("/agents");
  const shown = card(page, "stub");
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();

  // Replaced: asked first, sent once, with the version the form opened with.
  await openEdit(page);
  await field(page, "Token").fill(NEW_KEY);
  await press(page, "Save");
  await expect(asks(page)).toContainText(
    "The token of stub will be replaced from the next run",
  );
  await expect(asks(page)).not.toContainText(IN_CLEAR);
  await press(page, "Confirm");
  await expect(editForm(page)).toBeHidden();
  await expect(shown.getByText("Token ends in 0002")).toBeVisible();
  await expect(shown.getByText("Token ends in 0001")).toHaveCount(0);
  expect(service.changes).toEqual([
    {
      method: "PATCH",
      path: `/agents/${STUB_ID}`,
      body: { version: 1, token: NEW_KEY },
    },
  ]);
  await expectNoToken(page);

  // Removed: Remove token asks first, and the confirmation says what that means.
  await openEdit(page);
  await press(page, "Remove token");
  await expect(asks(page)).toContainText("Remove the token of stub?");
  await expect(asks(page)).toContainText(
    "An agent whose card asks for a token cannot be used without one",
  );
  expect(service.changes).toHaveLength(1);
  await press(page, "Confirm");
  await expect(editForm(page)).toBeHidden();
  await expect(shown.getByText(/Token ends in/)).toHaveCount(0);
  await expect(shown.getByText("Asks for a token")).toBeVisible();
  await expect(shown.getByText(CREDENTIAL_MISSING)).toBeVisible();
  expect(service.changes[1]).toEqual({
    method: "PATCH",
    path: `/agents/${STUB_ID}`,
    body: { version: 2, token: null },
  });
  expect(service.tokenOf("stub")).toBeUndefined();
  await expectNoToken(page);
});

test("a move says whether the stored token is kept or discarded; one that would discard it where a token is asked for is refused, and one with a new token is saved", async ({
  page,
}) => {
  const service = await new AgentService(
    savedAgent("stub", { url: SECURE, credential: "bearer" }),
  )
    .withToken("stub", KEY)
    .listsHost(REMOTE_HOST)
    .listsHost("remote-agents.example:9444")
    .asksForToken(REMOTE_HOST)
    .asksForToken("remote-agents.example:9444")
    .serve(page);
  await page.goto("/agents");
  const shown = card(page, "stub");

  // The path alone: the token is kept.
  await openEdit(page);
  await expect(field(page, "Address")).toHaveValue(SECURE);
  await field(page, "Address").fill(`https://${REMOTE_HOST}/other`);
  await press(page, "Save");
  await expect(asks(page)).toContainText(
    "The stored token of stub will be kept: only the path of the address changes.",
  );
  await press(page, "Confirm");
  await expect(editForm(page)).toBeHidden();
  await expect(
    shown.getByText(`https://${REMOTE_HOST}/other`, { exact: true }),
  ).toBeVisible();
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();

  // Another port, without a token: discarded, and the card there asks for one, so the
  // service refuses and nothing changes.
  await openEdit(page);
  await field(page, "Address").fill("https://remote-agents.example:9444/a2a");
  await press(page, "Save");
  await expect(asks(page)).toContainText(
    "The stored token of stub will be discarded",
  );
  await press(page, "Confirm");
  await expect(editForm(page).getByRole("alert")).toHaveText(
    CREDENTIAL_MISSING,
  );
  expect(service.tokenOf("stub")).toBe(KEY);
  await press(page, "Cancel");
  await expect(
    shown.getByText(`https://${REMOTE_HOST}/other`, { exact: true }),
  ).toBeVisible();
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();

  // The same move with the token typed: saved, and the card shows the new place's hint.
  await openEdit(page);
  await field(page, "Address").fill("https://remote-agents.example:9444/a2a");
  await field(page, "Token").fill(KEY);
  await press(page, "Save");
  await expect(asks(page)).not.toContainText("discarded");
  await press(page, "Confirm");
  await expect(editForm(page)).toBeHidden();
  await expect(
    shown.getByText("https://remote-agents.example:9444/a2a", { exact: true }),
  ).toBeVisible();
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();
  expect(service.changes.map(({ body }) => body)).toEqual([
    { version: 1, url: `https://${REMOTE_HOST}/other` },
    { version: 2, url: "https://remote-agents.example:9444/a2a" },
    { version: 2, url: "https://remote-agents.example:9444/a2a", token: KEY },
  ]);
  await expectNoToken(page);
});

test("a refused token is said at the token field or over the form in the service's words, and never repeated", async ({
  page,
}) => {
  const service = await new AgentService()
    .listsHost(REMOTE_HOST)
    .acceptsFromCaller(KEY)
    .serve(page);
  await page.goto("/agents");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await field(page, "Name").fill("stub");
  await field(page, "Address").fill(SECURE);

  // A caller's token.
  await field(page, "Token").fill(KEY);
  await press(page, "Save");
  await expectRefusedAt(page, "Token", TOKEN_NOT_ALLOWED);

  // A token that breaks the rule.
  await field(page, "Token").fill("short token");
  await press(page, "Save");
  await expectRefusedAt(page, "Token", TOKEN_RULE);

  // Without the secret, over the form.
  service.withoutSecret();
  await field(page, "Token").fill(NEW_KEY);
  await press(page, "Save");
  await expect(addForm(page).getByRole("alert")).toHaveText(
    SECRET_NOT_CONFIGURED,
  );
  expect(service.agents).toEqual([]);

  // Closed: nothing of what was typed is left.
  await press(page, "Cancel");
  await expect(addForm(page)).toBeHidden();
  await expectNoToken(page);
});

test("an agent whose stored token cannot be read says so, and its form asks for the token again", async ({
  page,
}) => {
  await new AgentService(
    savedAgent("stub", {
      url: SECURE,
      token_hint: "0001",
      credential: "bearer",
      state: "unreachable",
      reason: CREDENTIAL_UNREADABLE,
    }),
  )
    .listsHost(REMOTE_HOST)
    .asksForToken(REMOTE_HOST)
    .serve(page);
  await page.goto("/agents");
  const shown = card(page, "stub");
  await expect(shown.getByText(CREDENTIAL_UNREADABLE)).toBeVisible();

  await openEdit(page);
  await expect(field(page, "Token")).toHaveValue("");
  await expect(field(page, "Token")).toHaveAttribute(
    "placeholder",
    "Enter the token again",
  );
  await expect(
    editForm(page).getByRole("button", { name: "Remove token" }),
  ).toBeVisible();

  // Entered again: the agent is tried again from the next run.
  await field(page, "Token").fill(KEY);
  await press(page, "Save");
  await press(page, "Confirm");
  await expect(editForm(page)).toBeHidden();
  await expect(shown.getByText(CREDENTIAL_UNREADABLE)).toHaveCount(0);
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();
  await expectNoToken(page);
});

test("an environment agent's card shows its token's hint and offers no form", async ({
  page,
}) => {
  await answerAgents(page, {
    list: agentList(
      environmentAgent("alpha", { token_hint: "0001", credential: "bearer" }),
    ),
  });
  await page.goto("/agents");
  const shown = card(page, "alpha");
  await expect(shown.getByText("Token ends in 0001")).toBeVisible();
  await expect(shown.getByText("Asks for a token")).toBeVisible();
  await expect(shown.getByText("From the environment")).toBeVisible();
  await expect(shown.getByRole("button", { name: "Edit" })).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expectNoToken(page);
});

test("cards say when a token is not used, and why an agent cannot be used for its credential", async ({
  page,
}) => {
  await answerAgents(page, {
    list: agentList(
      environmentAgent("alpha", { token_hint: "0001", credential: "none" }),
      environmentAgent("missing", {
        credential: "bearer",
        token_hint: null,
        state: "unreachable",
        reason: CREDENTIAL_MISSING,
      }),
      environmentAgent("other", {
        credential: "other",
        token_hint: null,
        state: "unreachable",
        reason: AUTH_REQUIRED,
      }),
      savedAgent("refused", {
        url: SECURE,
        token_hint: "0002",
        credential: "bearer",
        state: "unreachable",
        reason: CREDENTIAL_REFUSED,
      }),
      savedAgent("stub", {
        id: "1".repeat(32),
        url: SECURE.replace("/a2a", "/b"),
        token_hint: "0001",
        credential: "bearer",
        state: "unreachable",
        reason: CREDENTIAL_IS_CALLERS,
      }),
    ),
  });
  await page.goto("/agents");

  await expect(
    card(page, "alpha").getByText(
      "Token not used: the agent asks for no credential",
    ),
  ).toBeVisible();
  await expect(card(page, "alpha").getByText("Asks for a token")).toHaveCount(
    0,
  );
  await expect(
    card(page, "missing").getByText(CREDENTIAL_MISSING),
  ).toBeVisible();
  await expect(
    card(page, "missing").getByText("Asks for a token"),
  ).toBeVisible();
  await expect(card(page, "other").getByText(AUTH_REQUIRED)).toBeVisible();
  await expect(card(page, "other").getByText(/token/i)).toHaveCount(0);
  await expect(
    card(page, "refused").getByText(CREDENTIAL_REFUSED),
  ).toBeVisible();
  await expect(
    card(page, "stub").getByText(CREDENTIAL_IS_CALLERS),
  ).toBeVisible();
  await expectNoToken(page);
});
