/**
 * Chat page tests -- MEDIUM tier.
 *
 * Starting state, NDJSON streaming contract (not SSE), assistant
 * bubble grows as chunks arrive, error path, and mobile viewport.
 */

import { test, expect, type FrigateApp } from "../fixtures/frigate-test";

/**
 * Install a window.fetch override on the page so that POSTs to
 * chat/completion resolve with a real ReadableStream that emits the
 * given chunks over time. This is the only way to validate
 * chunk-by-chunk rendering through Playwright — page.route() does not
 * support streaming responses.
 *
 * Must be called BEFORE frigateApp.goto(). The override also exposes
 * `__chatRequests` on window so tests can assert the outgoing body.
 */
async function installChatStreamOverride(
  app: FrigateApp,
  chunks: Array<Record<string, unknown>>,
  opts: { chunkDelayMs?: number; status?: number } = {},
) {
  const { chunkDelayMs = 40, status = 200 } = opts;
  await app.page.addInitScript(
    ({ chunks, chunkDelayMs, status }) => {
      (window as unknown as { __chatRequests: unknown[] }).__chatRequests = [];
      // Count of mocked streams that emitted every chunk, so tests can wait
      // for a stream to finish instead of sleeping.
      (window as unknown as { __chatStreamsDone: number }).__chatStreamsDone =
        0;
      const origFetch = window.fetch;
      window.fetch = async (input, init) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : (input as Request).url;
        if (url.includes("chat/completion")) {
          const body =
            init?.body instanceof String || typeof init?.body === "string"
              ? JSON.parse(init!.body as string)
              : null;
          (
            window as unknown as { __chatRequests: unknown[] }
          ).__chatRequests.push({ url, body });
          if (status !== 200) {
            return new Response(JSON.stringify({ error: "boom" }), {
              status,
            });
          }
          const encoder = new TextEncoder();
          const stream = new ReadableStream({
            async start(controller) {
              for (const chunk of chunks) {
                await new Promise((r) => setTimeout(r, chunkDelayMs));
                controller.enqueue(
                  encoder.encode(JSON.stringify(chunk) + "\n"),
                );
              }
              controller.close();
              (
                window as unknown as { __chatStreamsDone: number }
              ).__chatStreamsDone += 1;
            },
          });
          return new Response(stream, { status: 200 });
        }
        return origFetch.call(window, input as RequestInfo, init);
      };
    },
    { chunks, chunkDelayMs, status },
  );
}

// Exercise the assistant and the switch to the local reader together.
test.beforeEach(async ({ frigateApp }) => {
  await frigateApp.installDefaults({
    config: {
      genai: {
        fixture: { provider: "ollama", model: "synthetic", roles: ["chat"] },
      },
    },
  });
});

test.describe("Chat — starting state @medium", () => {
  test("empty message list renders ChatStartingState with title and input", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/chat");
    await expect(
      frigateApp.page.getByRole("heading", { level: 1 }),
    ).toBeVisible({ timeout: 10_000 });
    await expect(frigateApp.page.getByPlaceholder(/ask/i)).toBeVisible();
    // Four quick-reply buttons from starting_requests.*
    const quickReplies = frigateApp.page.locator(
      "button:has-text('Show recent events'), button:has-text('Show camera status'), button:has-text('What happened'), button:has-text('Watch')",
    );
    await expect(quickReplies.first()).toBeVisible({ timeout: 5_000 });
  });
});

test.describe("Chat — streaming @medium", () => {
  test("submission POSTs to chat/completion with stream: true", async ({
    frigateApp,
  }) => {
    await installChatStreamOverride(frigateApp, [
      { type: "content", delta: "Hel" },
      { type: "content", delta: "lo" },
      {
        type: "messages",
        messages: [
          { role: "system", content: "sys" },
          { role: "user", content: "hello chat" },
          { role: "assistant", content: "Hello" },
        ],
      },
      { type: "done" },
    ]);
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("hello chat");
    await input.press("Enter");

    await expect
      .poll(
        async () =>
          frigateApp.page.evaluate(
            () =>
              (window as unknown as { __chatRequests: unknown[] })
                .__chatRequests?.length ?? 0,
          ),
        { timeout: 5_000 },
      )
      .toBeGreaterThan(0);

    const request = await frigateApp.page.evaluate(
      () =>
        (
          window as unknown as {
            __chatRequests: Array<{
              url: string;
              body: { stream: boolean; messages: Array<{ content: string }> };
            }>;
          }
        ).__chatRequests[0],
    );
    expect(request.body.stream).toBe(true);
    expect(
      request.body.messages[request.body.messages.length - 1].content,
    ).toBe("hello chat");
  });

  test("NDJSON content chunks accumulate in the assistant bubble", async ({
    frigateApp,
  }) => {
    await installChatStreamOverride(
      frigateApp,
      [
        { type: "content", delta: "Hel" },
        { type: "content", delta: "lo, " },
        { type: "content", delta: "world!" },
        {
          type: "messages",
          messages: [
            { role: "system", content: "sys" },
            { role: "user", content: "greet me" },
            { role: "assistant", content: "Hello, world!" },
          ],
        },
        { type: "done" },
      ],
      { chunkDelayMs: 50 },
    );
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("greet me");
    await input.press("Enter");

    await expect(frigateApp.page.getByText(/Hello, world!/i)).toBeVisible({
      timeout: 10_000,
    });
  });

  test("tool calls in the chain render a ToolCallsGroup", async ({
    frigateApp,
  }) => {
    const toolTurn = [
      { role: "system", content: "sys" },
      { role: "user", content: "find people" },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: {
              name: "search_objects",
              arguments: '{"label":"person"}',
            },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "[]" },
    ];
    await installChatStreamOverride(frigateApp, [
      { type: "messages", messages: toolTurn },
      { type: "content", delta: "Searching for people." },
      {
        type: "messages",
        messages: [
          ...toolTurn,
          { role: "assistant", content: "Searching for people." },
        ],
      },
      { type: "done" },
    ]);
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("find people");
    await input.press("Enter");

    // ToolCallsGroup normalizes "search_objects" → "Search Objects" via
    // normalizeName(). Match the rendered display label instead.
    await expect(frigateApp.page.getByText(/search objects/i)).toBeVisible({
      timeout: 10_000,
    });
    await expect(
      frigateApp.page.getByText(/searching for people/i),
    ).toBeVisible({ timeout: 5_000 });
  });

  test("each model call's reasoning renders with its own message", async ({
    frigateApp,
  }) => {
    const toolTurn = [
      { role: "system", content: "sys" },
      { role: "user", content: "find people" },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: {
              name: "search_objects",
              arguments: '{"label":"person"}',
            },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "[]" },
    ];
    await installChatStreamOverride(frigateApp, [
      { type: "reasoning", delta: "first thought" },
      { type: "messages", messages: toolTurn },
      { type: "reasoning", delta: "second thought" },
      { type: "content", delta: "No people found." },
      {
        type: "messages",
        messages: [
          ...toolTurn,
          { role: "assistant", content: "No people found." },
        ],
      },
      { type: "done" },
    ]);
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("find people");
    await input.press("Enter");

    await expect(frigateApp.page.getByText("No people found.")).toBeVisible({
      timeout: 10_000,
    });
    // Two separate, collapsed reasoning bubbles; expanding both shows each
    // trace on its own rather than one concatenated block.
    const toggles = frigateApp.page.getByRole("button", {
      name: /show reasoning/i,
    });
    await expect(toggles).toHaveCount(2);
    // Expanding one relabels it to "Hide reasoning", so click the first
    // remaining "Show" toggle twice.
    await toggles.first().click();
    await expect(toggles).toHaveCount(1);
    await toggles.first().click();
    await expect(
      frigateApp.page.locator("pre", { hasText: /^first thought$/ }),
    ).toHaveCount(1);
    await expect(
      frigateApp.page.locator("pre", { hasText: /^second thought$/ }),
    ).toHaveCount(1);
  });

  test("a turn that ends without a final answer keeps its tool calls", async ({
    frigateApp,
  }) => {
    const toolTurn = [
      { role: "system", content: "sys" },
      { role: "user", content: "find people" },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: {
              name: "search_objects",
              arguments: '{"label":"person"}',
            },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "[]" },
    ];
    await installChatStreamOverride(frigateApp, [
      { type: "messages", messages: toolTurn },
      { type: "messages", messages: toolTurn },
      { type: "error", error: "iteration limit" },
      { type: "done" },
    ]);
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("find people");
    await input.press("Enter");

    await expect(
      frigateApp.page.getByRole("alert").filter({ hasText: /iteration limit/ }),
    ).toBeVisible({ timeout: 10_000 });
    await expect(frigateApp.page.getByText(/search objects/i)).toBeVisible();
  });

  test("assistant markdown renders only same-origin images", async ({
    frigateApp,
  }) => {
    const reply =
      "![leaked alt](https://evil.example/x.png?d=secret) " +
      "![local](/api/events/abc/thumbnail.webp) " +
      "[offsite](https://evil.example/page)";
    await installChatStreamOverride(frigateApp, [
      { type: "content", delta: reply },
      {
        type: "messages",
        messages: [
          { role: "system", content: "sys" },
          { role: "user", content: "show me" },
          { role: "assistant", content: reply },
        ],
      },
      { type: "done" },
    ]);
    const offsiteRequests: string[] = [];
    frigateApp.page.on("request", (req) => {
      if (req.url().includes("evil.example")) offsiteRequests.push(req.url());
    });
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("show me");
    await input.press("Enter");

    await expect(frigateApp.page.getByText("leaked alt")).toBeVisible({
      timeout: 10_000,
    });
    await expect(
      frigateApp.page.locator('img[src*="evil.example"]'),
    ).toHaveCount(0);
    await expect(
      frigateApp.page.locator('img[src="/api/events/abc/thumbnail.webp"]'),
    ).toHaveCount(1);
    const link = frigateApp.page.getByRole("link", { name: "offsite" });
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(offsiteRequests).toEqual([]);
  });
});

test.describe("Chat — stop @medium", () => {
  test("Stop button aborts an in-flight stream and freezes the partial message", async ({
    frigateApp,
  }) => {
    // A long chunk sequence with big delays gives us time to hit Stop.
    await installChatStreamOverride(
      frigateApp,
      [
        { type: "content", delta: "First chunk. " },
        { type: "content", delta: "Second chunk. " },
        { type: "content", delta: "Third chunk. " },
      ],
      { chunkDelayMs: 300 },
    );
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("slow response please");
    await input.press("Enter");

    // Wait for the first chunk to render
    await expect(frigateApp.page.getByText(/First chunk\./)).toBeVisible({
      timeout: 10_000,
    });

    // The Stop button is a destructive rounded button shown while isLoading.
    // It contains only an FaStop SVG icon (no visible text). Find it by the
    // destructive variant class or fall back to aria-label.
    const stopBtn = frigateApp.page
      .locator("button.bg-destructive, button[class*='destructive']")
      .first();
    await stopBtn.click({ timeout: 3_000 }).catch(async () => {
      await frigateApp.page
        .getByRole("button", { name: /stop|cancel/i })
        .first()
        .click();
    });

    // Third chunk should never appear.
    await expect(frigateApp.page.getByText(/Third chunk\./)).toHaveCount(0);
  });
});

test.describe("Chat — new chat @medium", () => {
  test("New chat during a tool-call turn stays cleared", async ({
    frigateApp,
  }) => {
    const toolTurn = [
      { role: "system", content: "sys" },
      { role: "user", content: "find people" },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: {
              name: "search_objects",
              arguments: '{"label":"person"}',
            },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "[]" },
    ];
    // The mocked stream ignores the abort signal, so its remaining chunks
    // and onDone still arrive after New chat: the stale request must not
    // write them into the cleared chat.
    await installChatStreamOverride(
      frigateApp,
      [
        { type: "messages", messages: toolTurn },
        { type: "content", delta: "Still answering" },
        {
          type: "messages",
          messages: [
            ...toolTurn,
            { role: "assistant", content: "Still answering" },
          ],
        },
        { type: "done" },
      ],
      { chunkDelayMs: 400 },
    );
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("find people");
    await input.press("Enter");

    await expect(frigateApp.page.getByText(/search objects/i)).toBeVisible({
      timeout: 10_000,
    });
    await frigateApp.page.getByRole("button", { name: "New chat" }).click();

    // Wait for the stale stream to deliver its last chunk, then confirm
    // nothing came back.
    await expect
      .poll(
        () =>
          frigateApp.page.evaluate(
            () =>
              (window as unknown as { __chatStreamsDone: number })
                .__chatStreamsDone,
          ),
        { timeout: 10_000 },
      )
      .toBe(1);
    await expect(
      frigateApp.page.getByRole("heading", { level: 1 }),
    ).toBeVisible();
    await expect(frigateApp.page.getByText(/search objects/i)).toHaveCount(0);
    await expect(frigateApp.page.getByText("find people")).toHaveCount(0);
  });
});

test.describe("Chat — error @medium", () => {
  test("non-OK response renders an error banner", async ({ frigateApp }) => {
    await installChatStreamOverride(frigateApp, [], { status: 500 });
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("trigger error");
    await input.press("Enter");
    // The error banner is a role="alert" paragraph; target by role so we
    // don't collide with the user-message bubble that contains "trigger
    // error" (which would match /error/ in strict mode).
    await expect(
      frigateApp.page.getByRole("alert").filter({
        hasText: /boom|something went wrong/i,
      }),
    ).toBeVisible({ timeout: 5_000 });
  });
});

test.describe("Chat — attachment chip @medium", () => {
  test("attaching an event renders a ChatAttachmentChip", async ({
    frigateApp,
  }) => {
    // The chat starts with an empty message list (ChatStartingState).
    // After sending a message, ChatEntry with the paperclip button appears.
    // We use the stream override so the first message completes quickly.
    await installChatStreamOverride(frigateApp, [
      { type: "content", delta: "Done." },
      {
        type: "messages",
        messages: [
          { role: "system", content: "sys" },
          { role: "user", content: "hello" },
          { role: "assistant", content: "Done." },
        ],
      },
      { type: "done" },
    ]);
    await frigateApp.goto("/chat");

    // Send a first message to transition out of ChatStartingState so the
    // full ChatEntry (with the paperclip) is visible.
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.fill("hello");
    await input.press("Enter");
    // Wait for the assistant response to complete so isLoading becomes false
    // and the paperclip button is re-enabled.
    await expect(frigateApp.page.getByText(/Done\./i)).toBeVisible({
      timeout: 10_000,
    });

    // The paperclip button has aria-label from t("attachment_picker_placeholder")
    // = "Attach an event".
    const paperclip = frigateApp.page
      .getByRole("button", { name: /attach an event/i })
      .first();
    await expect(paperclip).toBeVisible({ timeout: 5_000 });
    await paperclip.click();

    // The popover shows a paste input with placeholder "Or paste event ID".
    const idInput = frigateApp.page
      .locator('input[placeholder*="event" i], input[aria-label*="attach" i]')
      .first();
    await expect(idInput).toBeVisible({ timeout: 3_000 });
    await idInput.fill("event-person-001");
    await frigateApp.page
      .getByRole("button", { name: /^attach$/i })
      .first()
      .click();

    await expect(
      frigateApp.page.getByText(/^person on front[ _]door$/i),
    ).toBeVisible({ timeout: 5_000 });
  });
});

test.describe("Chat — mobile @medium @mobile", () => {
  test.skip(({ frigateApp }) => !frigateApp.isMobile, "Mobile-only");

  test("chat input is focusable at mobile viewport", async ({ frigateApp }) => {
    await frigateApp.goto("/chat");
    const input = frigateApp.page.getByPlaceholder(/ask/i);
    await expect(input).toBeVisible({ timeout: 10_000 });
    await input.focus();
    await expect(input).toBeFocused();
  });
});

test.describe("Security reads @medium @mobile", () => {
  for (const width of [390, 768, 1440]) {
    test("local history and revocation " + width, async ({ frigateApp }) => {
      const { page } = frigateApp;
      const spanish = width !== 1440;
      await page.setViewportSize({ width, height: 850 });
      await page.emulateMedia({
        colorScheme: spanish ? "dark" : "light",
        forcedColors: width === 768 ? "active" : "none",
      });
      await page.addInitScript(
        (lang) => localStorage.setItem("frigate-ui-language", lang),
        spanish ? "es" : "en",
      );
      let revoked = false;
      await page.route("**/api/chat/security", (route) => {
        const query = route.request().postDataJSON();
        return route.fulfill({
          json: revoked
            ? { revision: "changed" }
            : query.question
              ? {
                  kind: "events",
                  status: "ok",
                  revision: "current",
                  dataRevision: "v1",
                  timezone: "America/Montevideo",
                  cutoff: 1700000000,
                  start: 1699999900,
                  end: 1700000000,
                  cameras: ["front"],
                  selector: "off",
                  rows: [{ event: "1-a", label: "<script>fake</script>" }],
                  coverage: [],
                }
              : { revision: "current" },
        });
      });
      await frigateApp.goto("/chat");
      await page
        .getByRole("button", { name: /Local security|Seguridad local/i })
        .click();
      const input = page.getByRole("textbox", {
        name: /Ask about security|Consultá sobre seguridad/i,
      });
      await input.fill(spanish ? "Eventos" : "Events");
      await input.press("Enter");
      await expect(page.getByText(/<script>fake/)).toBeVisible();
      await page
        .getByRole("textbox", { name: /Chat name|Nombre del chat/i })
        .fill("Fixture");
      await page.getByRole("button", { name: /^(New|Nuevo)$/ }).click();
      await expect(page.getByText(/<script>fake/)).toHaveCount(0);
      await page.getByRole("button", { name: "Fixture" }).click();
      await expect(page.getByText(/<script>fake/)).toBeVisible();
      await page.getByRole("button", { name: /^(Delete|Borrar)$/ }).click();
      await expect(page.getByText(/<script>fake/)).toHaveCount(0);
      await input.fill("Events");
      await input.press("Enter");
      await expect(page.getByText(/<script>fake/)).toBeVisible();
      revoked = true;
      await page
        .getByRole("button", { name: /Open in Explore|Abrir en Explorar/ })
        .click();
      await expect(page.getByText(/<script>fake/)).toHaveCount(0);
      await expect(
        page.getByText(/access expired|acceso venció/i),
      ).toBeVisible();
    });
  }
});

test.describe(() => {
  test.use({
    expectedErrors: [
      /^failed: net::ERR_ABORTED http:\/\/localhost:\d+\/api\/chat\/security$/,
    ],
  });
  test("Security read cancellation preserves a draft @medium @mobile", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    let release!: () => void;
    const waiting = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/chat/security", async (route) => {
      if (route.request().postDataJSON().question) {
        await waiting;
        await route.abort();
      } else {
        await route.fulfill({ json: { revision: "fixture" } });
      }
    });
    try {
      await frigateApp.goto("/chat");
      await page.getByRole("button", { name: "Local security" }).click();
      const input = page.getByRole("textbox", { name: "Ask about security" });
      await input.fill("Events");
      await input.press("Enter");
      await page.getByRole("button", { name: "Cancel" }).click();
      await expect(page.getByText("Canceled. You can retry.")).toBeVisible();
      await expect(input).toHaveValue("Events");
      await expect(input).toBeFocused();
    } finally {
      release();
    }
  });
});

test("late verification cannot restore a revoked thread @high @mobile", async ({
  frigateApp,
}) => {
  const { page } = frigateApp;
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => {
    release = resolve;
  });
  let state: "normal" | "hold" | "revoked" = "normal";
  let holding = false;
  await page.route("**/api/chat/security", async (route) => {
    if (state === "hold") {
      holding = true;
      state = "revoked";
      await delayed;
      return route.fulfill({
        headers: { "x-fixture": "delayed" },
        json: { revision: "original", sensors: true },
      });
    }
    return route.fulfill({
      json: {
        revision: state === "revoked" ? "new" : "original",
        sensors: true,
      },
    });
  });
  await frigateApp.goto("/chat");
  await page.getByRole("button", { name: "Local security" }).click();
  const title = page.getByRole("textbox", { name: "Chat name" });
  await expect(
    page.getByRole("button", { name: "Sensor status", exact: true }),
  ).toBeVisible();
  await title.fill("First thread");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await title.fill("Second thread");
  await page.getByRole("button", { name: "New", exact: true }).click();
  state = "hold";
  const late = page.waitForResponse(
    (response) => response.headers()["x-fixture"] === "delayed",
  );
  try {
    await page.getByRole("button", { name: "First thread" }).click();
    await expect.poll(() => holding).toBe(true);
    await page.getByRole("button", { name: "Second thread" }).click();
    await expect(page.getByText(/access expired/i)).toBeVisible();
  } finally {
    release();
  }
  await (await late).finished();
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
  await expect(
    page.getByRole("button", { name: "Sensor status", exact: true }),
  ).toHaveCount(0);
  await expect(title).toHaveValue("");
  await expect(
    page.getByRole("button", { name: /First thread|Second thread/ }),
  ).toHaveCount(0);
  await expect(page.getByText(/access expired/i)).toBeVisible();
});

test("security chat initializes without crypto.randomUUID on HTTP LAN", async ({
  frigateApp,
}) => {
  const { page } = frigateApp;
  await page.addInitScript(() => {
    Object.defineProperty(window.crypto, "randomUUID", {
      value: undefined,
      configurable: true,
    });
  });
  await page.route("**/api/chat/security", async (route) =>
    route.fulfill({ json: { revision: "lan-1", sensors: false } }),
  );
  await frigateApp.goto("/chat");
  await page.getByRole("button", { name: "Local security" }).click();
  await expect(page.getByRole("textbox", { name: "Chat name" })).toBeVisible();
});
