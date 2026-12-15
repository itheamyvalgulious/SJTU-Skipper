import { expect, spyOn, test } from "bun:test";
import { mkdtemp, rm, stat, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { type AuthStorageData, Effort } from "@oh-my-pi/pi-ai";
import { registerOAuthProvider, unregisterOAuthProvider } from "@oh-my-pi/pi-ai/oauth";
import { wrapSteeringForModel } from "@oh-my-pi/pi-coding-agent/session/messages";
import { INLINE_OUTPUT_CHARS } from "@oh-my-pi/pi-coding-agent/task/result-summary";
import { hashlineFileHash } from "@oh-my-pi/pi-natives";
import type { RuntimeCallback } from "./extensions";
import type { SceneReviewReport } from "./review";
import { Runtime } from "./runtime";
import {
  AgentRole,
  type CreateSessionInput,
  type GenerateInput,
  IpcMethod,
  type PersistenceSnapshot,
  type RoleDefinition,
  type RuntimeBootstrap,
  RuntimeEvent,
  type RuntimeEventData,
  runtimeBootstrapSchema,
  validate,
  WorkspaceTool,
} from "./schemas";

type CompletionCallbackRequest = Extract<
  Parameters<RuntimeCallback>[0],
  { kind: "completion_hook" }
>;

const registeredRoles: RoleDefinition[] = [
  { id: "note_chunk", title: "Chunk", input: ["text"] },
  { id: "note_writer", title: "Writer", input: ["text"] },
  { id: "note_assistant", title: "Assistant", input: ["text"], default_selector: "@note_writer" },
  { id: "note_review", title: "Review", input: ["text"] },
  { id: "ask_instant", title: "Instant", input: ["text"] },
  { id: "ask_research", title: "Research", input: ["text"] },
  { id: "board_recognition", title: "Board", input: ["text", "image"] },
  { id: "default", title: "Default", input: ["text"] },
  { id: "compaction", title: "Compaction", input: ["text"] },
];

const fixedRoles = (defaultSelector: string): Record<string, string> =>
  Object.fromEntries(
    registeredRoles.map(({ id: role }) => [
      role,
      role === AgentRole.DEFAULT ? defaultSelector : "@default",
    ]),
  );

test("first request creates missing runtime configuration", async () => {
  const directory = await mkdtemp(path.join(tmpdir(), "runtime-init-"));
  const root = path.join(directory, "missing");
  const runtime = new Runtime(root);
  try {
    await runtime.dispatch(IpcMethod.PING, {}, () => {});
    expect((await stat(path.join(root, "models.yml"))).mode & 0o777).toBe(0o600);
  } finally {
    await runtime.close();
    await rm(directory, { recursive: true, force: true });
  }
});

test("default configuration persists once", async () => {
  const root = await mkdtemp(path.join(tmpdir(), "runtime-defaults-"));
  const snapshots: PersistenceSnapshot[] = [];
  const runtime = new Runtime(root, {
    save: (snapshot) => snapshots.push(structuredClone(snapshot)),
  });
  try {
    await runtime.dispatch(IpcMethod.PING, {}, () => {});
    await runtime.dispatch(IpcMethod.INFO, {}, () => {});
    const catalog = await runtime.dispatch(IpcMethod.CATALOG, {}, () => {});
    expect(snapshots).toHaveLength(1);
    expect(snapshots[0].settings?.roles.default).toBe(catalog.selectors.default);
    expect(catalog.roles.default).toBeDefined();
    expect(snapshots[0].settings?.roles.compaction).toBe("@default");
    expect(catalog.roles.compaction).toEqual(catalog.roles.default);
    expect((await stat(path.join(root, "roles.yml"))).mode & 0o777).toBe(0o600);
  } finally {
    await runtime.close();
    await rm(root, { recursive: true, force: true });
  }
});

async function persistenceFixture(credentials: AuthStorageData = {}) {
  const root = await mkdtemp(path.join(tmpdir(), "runtime-persistence-"));
  const snapshots: PersistenceSnapshot[] = [];
  const events: { event?: string; name?: RuntimeEvent; data: RuntimeEventData }[] = [];
  const bootstrap: RuntimeBootstrap = validate(
    runtimeBootstrapSchema,
    {
      models: {
        providers: {
          local: {
            api: "openai-completions",
            auth: "none",
            baseUrl: "http://127.0.0.1:1/v1",
            models: [{ id: "proof", input: ["text", "image"], reasoning: true }],
          },
        },
      },
      roles: fixedRoles("local/proof:off"),
      credentials,
    },
    "runtime bootstrap",
  );
  const runtime = new Runtime(
    root,
    {
      models: bootstrap.models,
      roles: bootstrap.roles,
      credentials: bootstrap.credentials,
      save: (snapshot) => snapshots.push(structuredClone(snapshot)),
    },
    undefined,
    registeredRoles,
  );
  const emit = (name: RuntimeEvent, data: RuntimeEventData) => events.push({ name, data });
  return {
    root,
    runtime,
    snapshots,
    events,
    emit,
    async close() {
      await runtime.close();
      await rm(root, { recursive: true, force: true });
    },
  };
}

test("last provider deletion persists an unconfigured state", async () => {
  const fixture = await persistenceFixture();
  let restored: Runtime | undefined;
  try {
    const before = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    const removed = await fixture.runtime.dispatch(
      IpcMethod.PROVIDER_REMOVE,
      { provider: "local" },
      fixture.emit,
    );
    expect(removed.providers).toEqual([]);
    expect(removed.roles).toEqual({});
    expect(removed.selectors).toEqual(before.selectors);
    // biome-ignore lint/style/noNonNullAssertion: Provider deletion persists settings before dispatch returns.
    const settings = fixture.snapshots.at(-1)!.settings!;
    expect(settings.models.providers).toEqual({});
    await fixture.runtime.close();
    restored = new Runtime(
      fixture.root,
      { ...settings, save: () => {} },
      undefined,
      registeredRoles,
    );
    expect((await restored.dispatch(IpcMethod.CATALOG, {}, fixture.emit)).providers).toEqual([]);
    expect((await restored.dispatch(IpcMethod.INFO, {}, fixture.emit)).roles).toEqual({});
    await expect(
      restored.dispatch(
        IpcMethod.GENERATE,
        {
          role: AgentRole.DEFAULT,
          messages: [{ role: "user", content: "Read" }],
        },
        fixture.emit,
      ),
    ).rejects.toThrow(Error);
    const added = await restored.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: before.definitions.models,
        roles: before.definitions.roles,
      },
      fixture.emit,
    );
    expect(added.providers.map((provider) => provider.id)).toEqual(["local"]);
    expect(added.roles.default.model).toBe("proof");
  } finally {
    await restored?.close();
    await fixture.close();
  }
});

test("object configuration preserves raw definitions and fixed role suffixes", async () => {
  const fixture = await persistenceFixture();
  try {
    const initial = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    const models = initial.definitions.models;
    models.providers.local.headers = { "X-Test": "preserved" };
    models.providers.local.models[0].compat = {
      extraBody: { nested: { enabled: true }, optional: null },
    };
    const roles = {
      ...fixedRoles("local/proof"),
      note_writer: "@default:high",
      note_chunk: "@note_writer",
    };

    await fixture.runtime.dispatch(IpcMethod.CONFIGURE, { models, roles }, fixture.emit);
    const catalog = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(catalog.definitions).toEqual({ models, roles });
    expect(catalog.definition_schema).toHaveProperty("properties.providers");
    expect(catalog.roles.note_writer.thinkingLevel).toBe(Effort.High);
    expect(catalog.roles.note_chunk).toEqual(catalog.roles.note_writer);
    expect(catalog.selectors.default).toBe("local/proof");
    const rows = structuredClone(models.providers.local.models);
    rows[0].name = "Renamed";
    await fixture.runtime.dispatch(
      IpcMethod.MODELS_SET,
      {
        provider: "local",
        models: rows,
      },
      fixture.emit,
    );
    const edited = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(edited.definitions.models.providers.local.models).toEqual(rows);
    expect(edited.definitions.models.providers.local.headers).toEqual({ "X-Test": "preserved" });
    await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      {
        role: "note_review",
        selector: "@note_writer:low",
      },
      fixture.emit,
    );
    const updated = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(updated.definitions.roles.note_review).toBe("@note_writer:low");
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.CONFIGURE,
        {
          models,
          roles: { ...roles, note_writer: "@note_chunk:high", note_chunk: "@note_writer" },
        },
        fixture.emit,
      ),
    ).rejects.toThrow(Error);
    await fixture.runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models,
        roles: { ...roles, custom: "@default" },
      },
      fixture.emit,
    );
    const normalized = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(normalized).not.toHaveProperty("selectors.custom");
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.CONFIGURE,
        {
          models,
          roles: { ...roles, note_writer: "@missing" },
        },
        fixture.emit,
      ),
    ).rejects.toThrow(Error);
    await fixture.runtime.dispatch(
      IpcMethod.CONFIGURE,
      { models, roles: { default: "local/proof" } },
      fixture.emit,
    );
    const filled = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(filled).toHaveProperty("selectors.note_writer", "@default");
  } finally {
    await fixture.close();
  }
});

test("bootstrap preserves accounts without emitting secrets", async () => {
  const credentials: AuthStorageData = {
    local: { type: "api_key", key: "bootstrap-key" },
    accounts: [
      {
        type: "oauth",
        access: "first-access",
        refresh: "first-refresh",
        expires: 4_000_000_000_000,
        accountId: "first",
      },
      {
        type: "oauth",
        access: "second-access",
        refresh: "second-refresh",
        expires: 4_000_000_000_000,
        accountId: "second",
      },
    ],
  };
  const fixture = await persistenceFixture(credentials);
  try {
    const catalog = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(fixture.snapshots).toEqual([]);
    expect(fixture.events).toEqual([]);
    expect(JSON.stringify(catalog)).not.toContain("bootstrap-key");
    expect(JSON.stringify(catalog)).not.toContain("first-refresh");
    await fixture.runtime.dispatch(
      IpcMethod.CREDENTIALS,
      { provider: "another", key: "another-key" },
      fixture.emit,
    );
    expect(fixture.snapshots.at(-1)?.credentials).toEqual({
      ...credentials,
      another: { type: "api_key", key: "another-key" },
    });
  } finally {
    await fixture.close();
  }
});

test("bootstrap rejects null configuration", () => {
  expect(() =>
    validate(runtimeBootstrapSchema, { models: null, credentials: {} }, "runtime bootstrap"),
  ).toThrow();
  expect(() =>
    validate(runtimeBootstrapSchema, { roles: null, credentials: {} }, "runtime bootstrap"),
  ).toThrow();
});

test("only valid configuration edits persist", async () => {
  const fixture = await persistenceFixture();
  try {
    await fixture.runtime.dispatch(IpcMethod.PING, {}, fixture.emit);
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.ROLE_SET,
        {
          role: "note_writer",
          selector: "local/missing:high",
        },
        fixture.emit,
      ),
    ).rejects.toThrow();
    expect(fixture.snapshots).toEqual([]);
    await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      {
        role: "note_writer",
        selector: "local/proof:high",
      },
      fixture.emit,
    );
    expect(fixture.snapshots).toHaveLength(1);
    expect(fixture.snapshots[0].settings?.roles.note_writer).toBe("local/proof:high");
    await fixture.runtime.dispatch(
      IpcMethod.MODELS_SET,
      {
        provider: "local",
        models: [{ id: "proof", input: ["text", "image"], reasoning: true, contextWindow: 64000 }],
      },
      fixture.emit,
    );
    expect(fixture.snapshots).toHaveLength(2);
    expect(fixture.snapshots[1].settings?.models.providers.local.models[0].contextWindow).toBe(
      64000,
    );
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.CONFIGURE,
        {
          models: "providers: {local: {models: []}}",
          roles: "default: local/proof:off",
        },
        fixture.emit,
      ),
    ).rejects.toThrow();
    expect(fixture.snapshots).toHaveLength(2);
  } finally {
    await fixture.close();
  }
});

test("key changes and logout persist credential snapshots", async () => {
  const fixture = await persistenceFixture({ retained: { type: "api_key", key: "retained-key" } });
  try {
    await fixture.runtime.dispatch(
      IpcMethod.CREDENTIALS,
      { provider: "local", key: "saved-key" },
      fixture.emit,
    );
    expect(fixture.snapshots.at(-1)?.credentials).toEqual({
      retained: { type: "api_key", key: "retained-key" },
      local: { type: "api_key", key: "saved-key" },
    });
    await fixture.runtime.dispatch(
      IpcMethod.IMPORT_CREDENTIALS,
      {
        provider: "local",
        credential: {
          type: "oauth",
          access: "import-access",
          refresh: "import-refresh",
          expires: 4_000_000_000_000,
          accountId: "imported",
        },
      },
      fixture.emit,
    );
    expect(fixture.snapshots.at(-1)?.credentials?.local).toEqual({
      type: "oauth",
      access: "import-access",
      refresh: "import-refresh",
      expires: 4_000_000_000_000,
      accountId: "imported",
    });
    await fixture.runtime.dispatch(IpcMethod.LOGOUT, { provider: "local" }, fixture.emit);
    expect(fixture.snapshots.at(-1)?.credentials).toEqual({
      retained: { type: "api_key", key: "retained-key" },
    });
    await fixture.runtime.dispatch(IpcMethod.LOGOUT, { provider: "retained" }, fixture.emit);
    expect(fixture.snapshots.at(-1)?.credentials).toEqual({});
    expect(fixture.events).toEqual([]);
  } finally {
    await fixture.close();
  }
});

test("OAuth refresh persists rotated tokens and sibling accounts", async () => {
  const provider = `runtime-refresh-${crypto.randomUUID()}`;
  registerOAuthProvider({
    id: provider,
    name: "Runtime refresh test",
    async login() {
      throw new Error("Login is not used");
    },
    getApiKey: (credential) => credential.access,
    async refreshToken(credential) {
      return {
        ...credential,
        access: "rotated-access",
        refresh: "rotated-refresh",
        expires: Date.now() + 3600000,
      };
    },
  });
  const fixture = await persistenceFixture({
    [provider]: [
      {
        type: "oauth",
        access: "expired-access",
        refresh: "old-refresh",
        expires: 1,
        accountId: "first",
      },
      {
        type: "oauth",
        access: "sibling-access",
        refresh: "sibling-refresh",
        expires: 4_000_000_000_000,
        accountId: "second",
      },
    ],
  });
  try {
    await fixture.runtime.dispatch(IpcMethod.PING, {}, fixture.emit);
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: The ping request initializes authentication.
    const auth = fixture.runtime["auth"]!;
    const row = auth.credentials
      .list(provider)
      .find((entry) => entry.credential.type === "oauth" && entry.credential.accountId === "first");
    if (!row) throw new Error("Missing first OAuth account");
    await auth.oauth.refresh(row.id);
    expect(fixture.snapshots.at(-1)?.credentials?.[provider]).toEqual([
      expect.objectContaining({
        access: "rotated-access",
        refresh: "rotated-refresh",
        accountId: "first",
      }),
      expect.objectContaining({
        access: "sibling-access",
        refresh: "sibling-refresh",
        accountId: "second",
      }),
    ]);
    expect(fixture.events).toEqual([]);
  } finally {
    unregisterOAuthProvider(provider);
    await fixture.close();
  }
});

test("OAuth refresh persists after runtime close", async () => {
  const provider = `runtime-close-refresh-${crypto.randomUUID()}`;
  const entered = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  registerOAuthProvider({
    id: provider,
    name: "Runtime close refresh test",
    async login() {
      throw new Error("Login is not used");
    },
    getApiKey: (credential) => credential.access,
    async refreshToken(credential) {
      entered.resolve();
      await release.promise;
      return {
        ...credential,
        access: "closing-access",
        refresh: "closing-refresh",
        expires: Date.now() + 3600000,
      };
    },
  });
  const fixture = await persistenceFixture({
    [provider]: {
      type: "oauth",
      access: "expired-access",
      refresh: "old-refresh",
      expires: 1,
      accountId: "closing-account",
    },
  });
  let access: Promise<void> | undefined;
  try {
    await fixture.runtime.dispatch(IpcMethod.PING, {}, fixture.emit);
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: The ping request initializes authentication.
    const auth = fixture.runtime["auth"]!;
    access = auth.oauth.refresh(auth.credentials.list(provider)[0].id).then(() => {});
    await entered.promise;
    await fixture.runtime.close();
    release.resolve();
    await access;
    expect(fixture.snapshots.at(-1)?.credentials?.[provider]).toEqual(
      expect.objectContaining({
        access: "closing-access",
        refresh: "closing-refresh",
        accountId: "closing-account",
      }),
    );
    expect(fixture.events).toEqual([]);
  } finally {
    release.resolve();
    await access;
    unregisterOAuthProvider(provider);
    await fixture.close();
  }
});

test("credential persistence errors fail requests", async () => {
  const root = await mkdtemp(path.join(tmpdir(), "runtime-persistence-error-"));
  const runtime = new Runtime(root, {
    save(snapshot) {
      if (snapshot.credentials) throw new Error("Storage is unavailable");
    },
  });
  try {
    await expect(
      runtime.dispatch(IpcMethod.CREDENTIALS, { provider: "local", key: "secret" }, () => {}),
    ).rejects.toThrow(Error);
    await expect(runtime.dispatch(IpcMethod.PING, {}, () => {})).rejects.toThrow(Error);
  } finally {
    await runtime.close();
    await rm(root, { recursive: true, force: true });
  }
});

test("generation honors disabled thinking", async () => {
  let body: { thinking?: { type: string } } | undefined;
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      body = (await request.json()) as { thinking?: { type: string } };
      return new Response(
        'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"Board"},"finish_reason":null}]}\n\ndata: {"id":"proof","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
        { headers: { "Content-Type": "text/event-stream" } },
      );
    },
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-thinking-"));
  const runtime = new Runtime(root);
  try {
    await runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: JSON.stringify({
          providers: {
            deepseek: {
              api: "openai-completions",
              auth: "none",
              baseUrl: `http://127.0.0.1:${server.port}/v1`,
              models: [{ id: "deepseek-flash", reasoning: true, input: ["text", "image"] }],
            },
          },
        }),
        roles: Bun.YAML.stringify(fixedRoles("deepseek/deepseek-flash:off")),
      },
      () => {},
    );
    const result = await runtime.dispatch(
      IpcMethod.GENERATE,
      {
        messages: [{ role: "user", content: "Read board" }],
      },
      () => {},
    );
    expect(result).toHaveProperty("content", "Board");
    expect(body).toHaveProperty("thinking.type", "disabled");
  } finally {
    await runtime.close();
    server.stop(true);
    await rm(root, { recursive: true, force: true });
  }
});

test("Manim inherits an existing role, then uses its saved model and credentials", async () => {
  const authorization: (string | null)[] = [];
  let stall = false;
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      if (new URL(request.url).pathname !== "/v1/chat/completions")
        return new Response(null, { status: 404 });
      authorization.push(request.headers.get("authorization"));
      if (stall) {
        const aborted = Promise.withResolvers<void>();
        request.signal.addEventListener("abort", () => aborted.resolve(), { once: true });
        await aborted.promise;
      }
      return sse(modelDelta({ reasoning_content: "K01", content: "C01" }, "stop", reportedUsage));
    },
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-manim-"));
  const runtime = new Runtime(root);
  const emit = () => {};
  try {
    await runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: JSON.stringify({
          providers: {
            "manim-local": {
              api: "openai-completions",
              auth: "apiKey",
              baseUrl: `http://127.0.0.1:${server.port}/v1`,
              models: [
                {
                  id: "deepseek-flash",
                  reasoning: true,
                  thinking: { mode: "effort", efforts: [Effort.High] },
                  input: ["text", "image"],
                },
              ],
            },
          },
        }),
        roles: "default: manim-local/deepseek-flash:off",
      },
      emit,
    );
    const inherited = await runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      { roles: [{ id: "manim_video", title: "Manim 视频", input: ["text"] }] },
      emit,
    );
    expect(inherited).toHaveProperty("selectors.manim_video", "@default");
    await runtime.dispatch(
      IpcMethod.CREDENTIALS,
      { provider: "manim-local", key: "test-project-key" },
      emit,
    );
    const configured = await runtime.dispatch(
      IpcMethod.ROLE_SET,
      {
        role: "manim_video",
        selector: "manim-local/deepseek-flash:high",
      },
      emit,
    );
    expect(configured).toHaveProperty("selectors.manim_video", "manim-local/deepseek-flash:high");
    const request = {
      role: "manim_video",
      messages: [{ role: "user" as const, content: "Plan the video" }],
      expected_model: "manim-local/deepseek-flash",
      expected_reasoning: "high",
      timeout_ms: 3000,
    };
    await expect(runtime.dispatch(IpcMethod.GENERATE, request, emit)).resolves.toHaveProperty(
      "content",
      "C01",
    );
    expect(new Set(authorization)).toEqual(new Set(["Bearer test-project-key"]));
    const attempts = authorization.length;
    await expect(
      runtime.dispatch(IpcMethod.GENERATE, { ...request, expected_reasoning: "off" }, emit),
    ).rejects.toThrow(Error);
    expect(authorization).toHaveLength(attempts);
    stall = true;
    await expect(
      runtime.dispatch(
        IpcMethod.GENERATE,
        {
          ...request,
          messages: [{ role: "user", content: "Slow Manim request" }],
          timeout_ms: 100,
        },
        emit,
      ),
    ).resolves.toHaveProperty("error.code", "generation_timeout");
  } finally {
    await runtime.close();
    server.stop(true);
    await rm(root, { recursive: true, force: true });
  }
});

interface ModelRequest {
  model?: string;
  tools?: { function: { name: string } }[];
  messages: { role: string; content?: string | { type: string; text?: string }[] }[];
}
function userTexts(request: ModelRequest) {
  return request.messages
    .filter((message) => message.role === "user")
    .map((message) => {
      if (typeof message.content === "string") return message.content;
      return (message.content ?? [])
        .filter((block) => block.type === "text")
        .map((block) => block.text ?? "")
        .join("");
    });
}
function taskWithoutReminder(text: string) {
  return text.replace(/^<system-reminder>\nToday: [^\n]+\n<\/system-reminder>/, "");
}
function nativeSteeringText(text: string) {
  const [message] = wrapSteeringForModel([
    { role: "user", content: text, steering: true, attribution: "user", timestamp: 0 },
  ]);
  if (message?.role !== "user" || typeof message.content !== "string")
    throw new Error("Native steering did not return user text");
  return message.content;
}
const reportedUsage = {
  prompt_tokens: 100,
  completion_tokens: 8,
  prompt_tokens_details: { cached_tokens: 20, cache_write_tokens: 4 },
};
function modelText(content: string, usage?: typeof reportedUsage) {
  return modelDelta({ content }, "stop", usage);
}
function modelDelta(
  delta: {
    content?: string;
    reasoning_content?: string;
    tool_calls?: {
      index: number;
      id: string;
      type: string;
      function: { name: string; arguments: string };
    }[];
  },
  reason: string,
  usage?: typeof reportedUsage,
) {
  return `data: ${JSON.stringify({ id: "proof", usage, choices: [{ index: 0, delta: { role: "assistant", ...delta }, finish_reason: null }] })}\n\ndata: ${JSON.stringify({ id: "proof", choices: [{ index: 0, delta: {}, finish_reason: reason }] })}\n\ndata: [DONE]\n\n`;
}
function modelTool(name: string, args: object, id: string) {
  return modelDelta(
    {
      tool_calls: [
        { index: 0, id, type: "function", function: { name, arguments: JSON.stringify(args) } },
      ],
    },
    "tool_calls",
  );
}
function sse(text: string) {
  return new Response(text, { headers: { "Content-Type": "text/event-stream" } });
}
async function localRuntime(
  respond: (body: ModelRequest) => Response | Promise<Response>,
  callback?: RuntimeCallback,
  options?: { priced?: boolean; textOnly?: boolean },
) {
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      return respond((await request.json()) as ModelRequest);
    },
  });
  const root = await mkdtemp(path.join(tmpdir(), "runtime-live-"));
  const roles = options?.textOnly
    ? registeredRoles.filter((role) => !role.input.includes("image"))
    : registeredRoles;
  const runtime = new Runtime(root, undefined, callback, roles);
  await runtime.dispatch(
    IpcMethod.CONFIGURE,
    {
      models: JSON.stringify({
        providers: {
          local: {
            api: "openai-completions",
            auth: "none",
            baseUrl: `http://127.0.0.1:${server.port}/v1`,
            models: [
              {
                id: "proof",
                reasoning: false,
                compat: { supportsDeveloperRole: false },
                input: options?.textOnly ? ["text"] : ["text", "image"],
                contextWindow: 128000,
                maxTokens: 4096,
                ...(options?.priced && {
                  cost: { input: 2, output: 4, cacheRead: 1, cacheWrite: 3 },
                }),
              },
            ],
          },
        },
      }),
      roles: Bun.YAML.stringify(
        Object.fromEntries(
          roles.map(({ id }) => [id, id === AgentRole.DEFAULT ? "local/proof:off" : "@default"]),
        ),
      ),
    },
    () => {},
  );
  return {
    runtime,
    root,
    async close() {
      await runtime.close();
      server.stop(true);
      await rm(root, { recursive: true, force: true });
    },
  };
}

test("session usage excludes prior runs", async () => {
  const fixture = await localRuntime(() => sse(modelText("OK", reportedUsage)));
  const emit = () => {};
  try {
    await fixture.runtime.dispatch(IpcMethod.CREATE_SESSION, { id: "usage" }, emit);
    const run = () =>
      fixture.runtime.dispatch(IpcMethod.RUN, { session_id: "usage", instruction: "next" }, emit);
    const first = await run();
    expect(first.total_tokens).toBeGreaterThan(0);
    expect(await run()).toMatchObject({
      total_tokens: first.total_tokens,
      input_tokens: first.input_tokens,
      output_tokens: first.output_tokens,
      cache_read_tokens: first.cache_read_tokens,
    });
  } finally {
    await fixture.close();
  }
});

test("configured instructions remain ordered user messages", async () => {
  const requests: ModelRequest[] = [];
  const fixture = await localRuntime((body) => {
    requests.push(body);
    return sse(modelText("Done without review"));
  });
  try {
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "role-prompt",
        prompt: "CONFIGURABLE_ROLE_INSTRUCTIONS",
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      {
        session_id: "role-prompt",
        instruction: "/literal task",
        follow_ups: ["first follow-up", "second follow-up"],
      },
      () => {},
    );
    expect(requests).toHaveLength(2);
    expect(userTexts(requests[0]).map(taskWithoutReminder)).toEqual([
      "CONFIGURABLE_ROLE_INSTRUCTIONS\n\n/literal task",
    ]);
    expect(userTexts(requests[1]).map(taskWithoutReminder)).toEqual([
      "CONFIGURABLE_ROLE_INSTRUCTIONS\n\n/literal task",
      "first follow-up",
      "second follow-up",
    ]);
    expect(
      requests[0].messages
        .filter((message) => message.role === "system")
        .some((message) =>
          JSON.stringify(message.content).includes("CONFIGURABLE_ROLE_INSTRUCTIONS"),
        ),
    ).toBe(false);
    expect(result).toHaveProperty("final_message", "Done without review");
    expect(result).toHaveProperty("review_passed", true);
  } finally {
    await fixture.close();
  }
});

test("request context changes without changing conversation history", async () => {
  const requests: ModelRequest[] = [];
  const events: { event?: string; name?: RuntimeEvent; data: RuntimeEventData }[] = [];
  const instruction = "Actual student question";
  const followUp = "Actual follow-up";
  let context = "ASK_ONLY_A";
  const fixture = await localRuntime(
    (body) => {
      requests.push(body);
      if (requests.length === 1) return sse(modelTool("lookup", {}, "first-lookup"));
      return sse(modelText("Answer"));
    },
    async (request) => {
      if (request.kind === "tool") {
        context = "ASK_ONLY_B";
        return { content: [{ type: "text", text: "Found" }], details: {} };
      }
      expect(request).toEqual({
        session_id: "ask-context",
        role: "ask_instant",
        kind: "context",
        name: "context",
        arguments: {},
      });
      return context;
    },
  );
  try {
    const { runtime } = fixture;
    const emit = (event: string, data: RuntimeEventData) => events.push({ event, data });
    const session: CreateSessionInput = {
      id: "ask-context",
      role: "ask_instant",
      compaction: {
        "compaction.methodOrder": ["soft"],
        "compaction.keepRecentTokens": 1,
      },
      extensions: {
        context: true,
        tools: [
          {
            name: "lookup",
            description: "Find a value.",
            parameters: { type: "object", properties: {} },
          },
        ],
      },
    };
    await runtime.dispatch(IpcMethod.CREATE_SESSION, session, emit);
    await runtime.dispatch(
      IpcMethod.RUN,
      {
        session_id: session.id,
        instruction,
        follow_ups: [followUp],
      },
      emit,
    );
    expect(requests).toHaveLength(3);
    const firstMessages = userTexts(requests[0]).map(taskWithoutReminder);
    expect(firstMessages).toHaveLength(2);
    expect(firstMessages[0].trimEnd().endsWith("ASK_ONLY_A")).toBe(true);
    expect(firstMessages[1]).toBe(instruction);
    for (const request of requests.slice(1)) {
      const payload = JSON.stringify(request.messages);
      expect(payload).not.toContain("ASK_ONLY_A");
      expect(payload.match(/ASK_ONLY_B/g)).toHaveLength(1);
      expect(
        userTexts(request)
          .map(taskWithoutReminder)
          .some((text) => text === instruction),
      ).toBe(true);
    }
    expect(userTexts(requests[2]).map(taskWithoutReminder).at(-1)).toBe(followUp);
    await runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      { id: "note-context", role: "note_chunk" },
      emit,
    );
    await runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "note-context", instruction: "Write notes" },
      emit,
    );
    expect(JSON.stringify(requests.at(-1)?.messages)).not.toContain("ASK_ONLY_");

    const beforeCompaction = requests.length;
    await runtime.dispatch(IpcMethod.COMPACT, { session_id: session.id }, emit);
    expect(requests.length).toBeGreaterThan(beforeCompaction);
    expect(JSON.stringify(requests.slice(beforeCompaction))).not.toContain("ASK_ONLY_");
    const liveUserTexts = userTexts(requests[2]).map(taskWithoutReminder);
    expect(liveUserTexts).toContain(instruction);
    expect(liveUserTexts).toContain(followUp);

    await runtime.dispatch(
      IpcMethod.RUN,
      { session_id: session.id, instruction: "Another question" },
      emit,
    );
    expect(JSON.stringify(requests.at(-1)?.messages)).toContain("ASK_ONLY_B");
    context = "";
    await runtime.dispatch(
      IpcMethod.RUN,
      { session_id: session.id, instruction: "New question" },
      emit,
    );
    expect(JSON.stringify(requests.at(-1)?.messages)).not.toContain("ASK_ONLY_");
    expect(JSON.stringify(events)).not.toContain("ASK_ONLY_");
  } finally {
    await fixture.close();
  }
});

const reviewScope = {
  role: "note_review",
  targets: ["note_knowledge.md", "note_gossip.md", "note_notice.md"],
  sources: ["lecture_source.md"],
};

const renderTool = {
  name: "render_tikz",
  description: "Render a diagram.",
  parameters: {
    type: "object",
    properties: { name: { type: "string" } },
    required: ["name"],
    additionalProperties: false,
  },
};
const png =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
const preview = { type: "image" as const, data: png, mimeType: "image/png" };
const graph = (name: string) => `tikz-graphs/${name}.tex`;
const selector = graph("*");
const hook = { owner: "test", id: "inspect", priority: 0 };

async function mappedNotes(root: string) {
  const files: Record<string, string> = { [selector]: path.join(root, "graphs") };
  for (const name of [...reviewScope.sources, ...reviewScope.targets]) {
    files[name] = path.join(root, "step", name);
    await Bun.write(files[name], "Original");
  }
  return files;
}

test.each([false, true])(
  "model tool images stay out of events and hooks (textOnly=%s)",
  async (textOnly) => {
    const events: RuntimeEventData[] = [];
    const hooks: CompletionCallbackRequest[] = [];
    const requests: ModelRequest[] = [];
    const details = { file: graph("a"), ok: true };
    const text = { type: "text" as const, text: "Rendered A" };
    const fixture = await localRuntime(
      (body) => {
        requests.push(body);
        return sse(
          requests.length === 1 ? modelTool("render_tikz", { name: "a" }, "a") : modelText("Done"),
        );
      },
      async (request) => {
        if (request.kind === "tool") return { content: [text, preview], details };
        if (request.kind === "completion_hook") hooks.push(request);
        return null;
      },
      { textOnly },
    );
    try {
      await fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id: "images",
          role: "note_writer",
          extensions: { tools: [renderTool], completion_hooks: [hook] },
        },
        () => {},
      );
      await fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: "images", instruction: "Preview" },
        (_, data) => events.push(data),
      );
      const wire = JSON.stringify(requests[1]?.messages);
      expect(wire).toContain(text.text);
      expect(wire.includes(`data:image/png;base64,${png}`)).toBe(!textOnly);
      expect(JSON.stringify([hooks, events])).not.toContain(png);
      const projected = { content: [text], details };
      expect(hooks[0]?.arguments.tool_calls[0]?.result).toMatchObject(projected);
      expect(
        events.find((event) => event.name === "render_tikz")?.result ??
          events.find((event) => event.result)?.result,
      ).toMatchObject(projected);
    } finally {
      await fixture.close();
    }
  },
);

test("workspace events distinguish empty creation, rename, deletion and remapped files", async () => {
  const diffs: RuntimeEventData[] = [];
  const seen: string[][] = [];
  const a = graph("a");
  const b = graph("b");
  const c = graph("c");
  const edit = (file: string, text: string, action: string) => ({
    input: `*** Begin Patch\n[${file}#${hashlineFileHash(text)}]\n${action}\n*** End Patch`,
  });
  const steps = [
    modelTool("write", { path: "note_knowledge.md", content: "Updated" }, "note"),
    modelTool("write", { path: a, content: "New" }, "update"),
    modelTool("write", { path: b, content: "" }, "empty"),
    modelTool("read", { path: a }, "read"),
    modelTool("edit", edit(a, "New", `MV ${c}`), "move"),
    modelTool("read", { path: c }, "read-moved"),
    modelTool("edit", edit(c, "New", "REM"), "delete"),
    modelTool("write", { path: "lecture_source.md", content: "Invalid" }, "readonly"),
    modelTool("edit", edit("note_knowledge.md", "Updated", "REM"), "required"),
    modelTool("edit", edit(b, "", "MV ../outside.tex"), "outside"),
  ];
  const fixture = await localRuntime(
    () => sse(steps.shift() ?? modelText("Done")),
    async (request) => {
      if (request.kind === "completion_hook") {
        const writes = request.arguments.tool_calls.filter((call) => call.name === "write");
        for (const call of writes.slice(0, 3)) expect(call.result).toMatchObject({ content: [] });
        seen.push(Object.keys(request.arguments.workspace).sort());
      }
      return null;
    },
  );
  try {
    const files = await mappedNotes(fixture.root);
    const dir = files[selector];
    await Bun.write(path.join(dir, "a.tex"), "Original");
    await Bun.write(path.join(dir, "ignore.svg"), "SVG");
    await Bun.write(path.join(dir, "nested/ignore.tex"), "Nested");
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "mapped",
        files,
        readonly: reviewScope.sources,
        tools: [WorkspaceTool.READ, WorkspaceTool.WRITE, WorkspaceTool.EDIT],
        extensions: { completion_hooks: [hook] },
      },
      () => {},
    );
    await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "mapped", instruction: "Edit" },
      (event, data) => {
        if (event === RuntimeEvent.FILE) diffs.push(data);
      },
    );
    expect(diffs.map(({ session_id: _, ...change }) => change)).toEqual([
      {
        file: "note_knowledge.md",
        path: files["note_knowledge.md"],
        previous: "Original",
        content: "Updated",
      },
      { file: a, path: path.join(dir, "a.tex"), previous: "Original", content: "New" },
      { file: b, path: path.join(dir, "b.tex"), content: "" },
      { file: a, path: path.join(dir, "a.tex"), previous: "New", deleted: true },
      { file: c, path: path.join(dir, "c.tex"), content: "New" },
      { file: c, path: path.join(dir, "c.tex"), previous: "New", deleted: true },
    ]);
    expect(seen).toEqual([[...reviewScope.sources, ...reviewScope.targets, b].sort()]);
    expect(await Bun.file(files["lecture_source.md"]).text()).toBe("Original");
    expect(await Bun.file(path.join(dir, "a.tex")).text()).toBe("Original");
    await symlink(files["lecture_source.md"], path.join(dir, "alias.tex"));
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id: "linked",
          files,
          readonly: reviewScope.sources,
        },
        () => {},
      ),
    ).rejects.toThrow(Error);
  } finally {
    await fixture.close();
  }
});

function diagramReport(name?: string, priority = 0) {
  return JSON.stringify({
    correct: !name,
    explanation: "Checked",
    confidence: 1,
    findings: name
      ? [
          {
            title: "Fix diagram",
            body: "Check labels",
            priority,
            confidence: 1,
            file_path: graph(name),
            line_start: 1,
            line_end: 1,
          },
        ]
      : [],
  });
}

function automaticResults(runtime: Runtime, id: string) {
  // biome-ignore lint/complexity/useLiteralKeys: Check attribution before the provider converts developer messages to user messages.
  const conversation = runtime["sessions"].get(id);
  if (!conversation) throw new Error(`Missing session: ${id}`);
  return conversation.session.messages.flatMap((message) => {
    if (message.role !== "developer") return [];
    const content: unknown = message.content;
    const body = Array.isArray(content) ? content.map((part) => part.text).join("") : content;
    if (typeof body !== "string" || !body.startsWith("{")) return [];
    const result = JSON.parse(body);
    if (result.kind !== "assistant" && result.kind !== "review") return [];
    expect(message).toMatchObject({ synthetic: true, attribution: "agent" });
    return [result];
  });
}

const assistant = { role: "note_assistant", limit: 2, system: "ASSISTANT_FIXTURE" };
const review = { ...reviewScope, system: "REVIEW_FIXTURE", prompt: "R", maxRounds: 0 };
const fileTools = [
  WorkspaceTool.READ,
  WorkspaceTool.GREP,
  WorkspaceTool.GLOB,
  WorkspaceTool.WRITE,
  WorkspaceTool.EDIT,
];

type ModelStep = string | (() => Promise<string | Response>);

async function groupRuntime(scripts: Record<string, ModelStep[]>, callback?: RuntimeCallback) {
  const requests: Record<string, ModelRequest[]> = {};
  const unexpected: string[] = [];
  const tools = new Map<string, string>();
  const files: RuntimeEventData[] = [];
  const children: RuntimeEventData[] = [];
  let active = 0;
  let peak = 0;
  const fixture = await localRuntime(async (body) => {
    const first = userTexts(body)[0] ?? "";
    const key = Object.keys(scripts).find((id) => first.includes(id));
    const step = key && scripts[key].shift();
    if (!key || !step) {
      unexpected.push(key ?? first);
      return Response.json({ error: { message: "E_SCRIPT" } }, { status: 400 });
    }
    requests[key] ??= [];
    requests[key].push(body);
    peak = Math.max(peak, ++active);
    try {
      const result = typeof step === "string" ? step : await step();
      return typeof result === "string" ? sse(result) : result;
    } finally {
      --active;
    }
  }, callback);
  function emit(name: RuntimeEvent, data: RuntimeEventData) {
    if (name === RuntimeEvent.SUBAGENT) children.push(data);
    if (name === RuntimeEvent.FILE) files.push(data);
    if (
      (name === RuntimeEvent.TOOL_RESULT || data.event === RuntimeEvent.TOOL_RESULT) &&
      data.tool_call_id
    ) {
      const result = data.result as { content: { text?: string }[] };
      tools.set(data.tool_call_id, result.content.map((part) => part.text ?? "").join(""));
    }
  }
  function value(id: string) {
    const text = tools.get(id);
    if (text === undefined) throw new Error(`Missing tool result: ${id}`);
    return JSON.parse(text);
  }
  return {
    ...fixture,
    requests,
    tools,
    value,
    files,
    children,
    emit,
    unexpected,
    get peak() {
      return peak;
    },
  };
}

const scenePass: SceneReviewReport = {
  scene_id: "C02",
  correct: true,
  route: "pass",
  confidence: 1,
  explanation: "Checked",
  findings: [],
  limits: "Preview",
};
const sceneEdit: SceneReviewReport = {
  ...scenePass,
  correct: false,
  route: "edit",
  findings: [
    {
      title: "Label",
      body: "Narrow the label",
      priority: 1,
      confidence: 1,
      file_path: "scene.py",
      line_start: 1,
      line_end: 1,
      section_id: "S01",
      timestamp_ms: 250,
      category: "visual",
    },
  ],
};
const sceneReplan: SceneReviewReport = {
  ...sceneEdit,
  route: "replan",
  findings: [{ ...sceneEdit.findings[0], category: "continuity", timestamp_ms: null }],
};
const sceneRun = { session_id: "scene", instruction: "EDITOR_TASK" };
const sceneTools = [
  {
    name: "render_manim",
    description: "Render a preview.",
    parameters: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "get_video_frame",
    description: "Read a preview frame.",
    parameters: {
      type: "object",
      properties: {
        video_number: { type: "integer", minimum: 1 },
        timestamp_ms: { type: "integer", minimum: 0 },
      },
      required: ["video_number", "timestamp_ms"],
      additionalProperties: false,
    },
  },
];

async function sceneRuntime(
  editor: ModelStep[],
  reviewer: ModelStep[],
  maxRounds: number,
  callback?: RuntimeCallback,
) {
  const fixture = await groupRuntime({ EDITOR_TASK: editor, REVIEW_SCENE: reviewer }, callback);
  const { runtime, emit, root } = fixture;
  try {
    await runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      {
        roles: [
          ...registeredRoles,
          { id: "manim_editor", title: "Editor", input: ["text"] },
          { id: "manim_review", title: "Reviewer", input: ["text"] },
        ],
      },
      emit,
    );
    const sources = ["brief.md", "outline.md", "source.md"];
    const targets = ["scene.py", "timing.md"];
    const files: Record<string, string> = {};
    for (const name of [...targets, ...sources]) {
      files[name] = path.join(root, "step", name);
      await Bun.write(files[name], name === "scene.py" ? "" : name);
    }
    await runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: sceneRun.session_id,
        role: "manim_editor",
        files,
        readonly: sources,
        tools: fileTools,
        meta: {
          review: {
            role: "manim_review",
            sceneId: "C02",
            system: "REVIEW_SCENE",
            prompt: "Review",
            sources,
            targets,
            maxRounds,
          },
        },
        extensions: {
          tools: sceneTools,
          reviewer: { tools: sceneTools },
          ...(callback && {
            completion_hooks: [{ owner: "manim-video", id: "verify", priority: 0 }],
          }),
        },
      },
      emit,
    );
    return fixture;
  } catch (error) {
    await fixture.close();
    throw error;
  }
}

test("scene SDK returns a structured edit and reviews the local correction before pass", async () => {
  const draft = "width = 20\nheight = 3";
  const fixed = "width = 8\nheight = 3";
  const report = { ...sceneEdit, explanation: "X".repeat(INLINE_OUTPUT_CHARS) };
  const frame = { video_number: 1, timestamp_ms: 250 };
  const calls: {
    role: string;
    id: string;
    name: string;
    args: unknown;
    file: string;
    code: string;
  }[] = [];
  const hooks: CompletionCallbackRequest[] = [];
  const fixture = await sceneRuntime(
    [
      modelTool("write", { path: "scene.py", content: draft }, "save"),
      modelTool("write", { path: "timing.md", content: "Duration: 3" }, "timing"),
      modelTool("render_manim", {}, "preview"),
      modelTool("get_video_frame", frame, "editor-frame"),
      modelTool("request_review", {}, "first"),
      modelTool("read", { path: "agent://review/findings/0?run=1" }, "finding"),
      modelTool("read", { path: "scene.py" }, "local"),
      modelTool(
        "edit",
        {
          input: `*** Begin Patch\n[scene.py#${hashlineFileHash(draft)}]\nPUT 1.=1:\n+width = 8\n*** End Patch`,
        },
        "patch",
      ),
      modelTool("render_manim", {}, "fixed"),
      modelTool("request_review", {}, "second"),
      modelText(JSON.stringify(sceneReplan)),
    ],
    [
      modelTool("render_manim", {}, "review-preview"),
      modelTool("get_video_frame", frame, "review-frame"),
      modelText(JSON.stringify({ ...scenePass, scene_id: "C01" })),
      modelText(JSON.stringify({ ...scenePass, findings: sceneEdit.findings })),
      modelText(JSON.stringify(report), reportedUsage),
      modelTool("render_manim", {}, "review-fixed"),
      modelText(JSON.stringify(scenePass), reportedUsage),
    ],
    0,
    async (request) => {
      if (request.kind === "completion_hook") {
        hooks.push(request);
        return null;
      }
      if (request.kind !== "tool") throw new Error("Unexpected callback");
      const { workspace, parameters } = request.arguments;
      const file = workspace["scene.py"];
      const code = await Bun.file(file).text();
      calls.push({
        role: request.role,
        id: request.session_id,
        name: request.name,
        args: parameters,
        file,
        code,
      });
      if (request.name === "get_video_frame")
        return { content: [{ type: "text", text: "250 ms" }, preview], details: frame };
      const details = {
        ok: true,
        video_number: 1,
        duration_ms: 3000,
        revision: hashlineFileHash(code),
        sections: [{ section_id: "S01", start_ms: 0, end_ms: 3000, screen: "Width" }],
      };
      return { content: [{ type: "text", text: JSON.stringify(details) }], details };
    },
  );
  try {
    const result = await fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit);
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.peak).toBe(1);
    expect(fixture.files).toMatchObject([
      { file: "scene.py", previous: "", content: draft },
      { file: "timing.md", previous: "timing.md", content: "Duration: 3" },
      { file: "scene.py", previous: draft, content: fixed },
    ]);
    const editor = { role: "manim_editor", id: "scene" };
    const reviewer = { role: "manim_review", id: "scene-review" };
    expect(calls).toMatchObject([
      { ...editor, name: "render_manim", args: {}, code: draft },
      { ...editor, name: "get_video_frame", args: frame, code: draft },
      { ...reviewer, name: "render_manim", args: {}, code: draft },
      { ...reviewer, name: "get_video_frame", args: frame, code: draft },
      { ...editor, name: "render_manim", args: {}, code: fixed },
      { ...reviewer, name: "render_manim", args: {}, code: fixed },
    ]);
    expect(calls[0].file).not.toBe(calls[2].file);
    for (const [key, requests] of Object.entries(fixture.requests)) {
      const isEditor = key === "EDITOR_TASK";
      for (const body of requests) {
        const names = body.tools?.map((item) => item.function.name) ?? [];
        for (const name of ["read", "grep", "glob", "get_video_frame", "render_manim"])
          expect(names).toContain(name);
        for (const name of ["write", "edit", "request_review"])
          expect(names.includes(name)).toBe(isEditor);
        for (const name of ["spawn_subagent", "wait_subagent", "render_tikz"])
          expect(names).not.toContain(name);
      }
      expect(JSON.stringify(requests.at(-1))).toContain(png);
    }
    expect(JSON.stringify([fixture.children, hooks])).not.toContain(png);
    expect(hooks.map(({ name, session_id }) => [name, session_id])).toEqual([
      ["manim-video/verify", "scene"],
    ]);
    expect(fixture.children.filter((data) => data.finished)).toMatchObject([
      { child_id: "scene-review", round: 1, stale: false },
      { child_id: "scene-review", round: 2, stale: false },
    ]);
    expect(fixture.value("first")).toMatchObject({
      status: "completed",
      passed: false,
      correct: false,
      route: "edit",
      scene_id: "C02",
      findings: 1,
      url: "agent://review?run=1",
    });
    expect(fixture.value("first")).not.toHaveProperty("output");
    expect(fixture.value("finding")).toEqual(report.findings[0]);
    expect(result.output_tokens).toBeGreaterThanOrEqual(2 * reportedUsage.completion_tokens);
    expect(fixture.value("second")).toMatchObject({ output: scenePass, passed: true, run: 2 });
    expect(automaticResults(fixture.runtime, "scene")).toEqual([]);
    expect(result.scene_review).toEqual({
      report: scenePass,
      round: 2,
      stale: false,
      exhausted: false,
    });
    expect(result.review_passed).toBe(true);
  } finally {
    await fixture.close();
  }
}, 15000);

test.each([scenePass, sceneEdit, sceneReplan])(
  "scene SDK keeps the final verdict after exhaustion ($route)",
  async (report) => {
    const hooks: string[] = [];
    const fixture = await sceneRuntime(
      [
        modelTool("request_review", {}, "review"),
        modelTool("request_review", {}, "repeat"),
        modelText(JSON.stringify(scenePass)),
      ],
      [modelText(JSON.stringify(report))],
      1,
      async ({ name }) => {
        hooks.push(name);
        return null;
      },
    );
    try {
      const result = await fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit);
      expect(fixture.unexpected).toEqual([]);
      expect(fixture.value("review")).toMatchObject({
        output: report,
        passed: report.correct,
        stale: false,
        exhausted: true,
      });
      expect(fixture.value("repeat")).toMatchObject({ passed: report.correct, exhausted: true });
      expect(fixture.requests.REVIEW_SCENE).toHaveLength(1);
      expect(hooks).toEqual(report.route === "replan" ? [] : ["manim-video/verify"]);
      expect(result.review_passed).toBe(report.correct);
      expect(result.scene_review).toEqual({ report, round: 1, stale: false, exhausted: true });
    } finally {
      await fixture.close();
    }
  },
);

test.each([0, 1])("scene SDK invalidates a replan after edits (limit=%i)", async (limit) => {
  const hooks: string[] = [];
  const fixture = await sceneRuntime(
    [
      modelTool("request_review", {}, "initial"),
      modelTool("write", { path: "timing.md", content: "new timing" }, "revise"),
      modelText("Done"),
      modelTool("request_review", {}, "retry"),
      modelText("Complete"),
    ],
    [modelText(JSON.stringify(sceneReplan)), modelText(JSON.stringify(scenePass))],
    limit,
    async ({ name }) => {
      hooks.push(name);
      return null;
    },
  );
  try {
    const result = await fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit);
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.value("initial")).toMatchObject({ output: sceneReplan, passed: false });
    expect(result.scene_review).toEqual(
      limit
        ? { round: 1, stale: true, exhausted: true, report: sceneReplan }
        : { round: 2, stale: false, exhausted: false, report: scenePass },
    );
    expect(result.review_passed).toBe(limit === 0);
    expect(hooks).toEqual(["manim-video/verify"]);
  } finally {
    await fixture.close();
  }
});

test("scene SDK checks the revised snapshot after a failed final render", async () => {
  const checked: string[] = [];
  const fixture = await sceneRuntime(
    [
      modelTool("request_review", {}, "original"),
      modelText("Ready"),
      modelTool("write", { path: "scene.py", content: "changed" }, "change"),
      modelText("Saved"),
      modelTool("request_review", {}, "changed"),
      modelText("Done"),
    ],
    [modelText(JSON.stringify(scenePass)), modelText(JSON.stringify(scenePass))],
    0,
    async (request) => {
      if (request.kind !== "completion_hook") throw new Error("Unexpected tool");
      checked.push(await Bun.file(request.arguments.workspace["scene.py"]).text());
      return checked.length === 1 ? { continue: "E_FINAL" } : null;
    },
  );
  try {
    const result = await fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit);
    expect(fixture.unexpected).toEqual([]);
    expect(checked).toEqual(["", "changed"]);
    expect(result.scene_review).toEqual({
      round: 2,
      stale: false,
      exhausted: false,
      report: scenePass,
    });
  } finally {
    await fixture.close();
  }
});

test("scene SDK coalesces concurrent requests without consuming reviewer mail", async () => {
  const fixture = await sceneRuntime(
    [
      modelDelta(
        {
          tool_calls: ["first", "duplicate"].map((id, index) => ({
            id,
            index,
            type: "function",
            function: { name: "request_review", arguments: JSON.stringify({ message: id }) },
          })),
        },
        "tool_calls",
      ),
      modelText("Done"),
    ],
    [
      modelTool("send_message", { to: "main", message: "REVIEW_MAIL" }, "mail"),
      modelText(JSON.stringify(scenePass)),
    ],
    0,
  );
  try {
    const result = await fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit);
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.value("first")).toMatchObject({ run: 1, output: scenePass });
    expect(fixture.value("duplicate")).toEqual({ id: "review", round: 1 });
    expect(
      JSON.stringify(fixture.requests.EDITOR_TASK.at(-1)?.messages).match(/REVIEW_MAIL/g),
    ).toHaveLength(1);
    expect(automaticResults(fixture.runtime, "scene")).toEqual([]);
    expect(result.scene_review?.round).toBe(1);
  } finally {
    await fixture.close();
  }
});

test("scene SDK defers an interrupted editor until the reviewer finishes", async () => {
  const started = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const fixture = await sceneRuntime(
    [modelTool("request_review", {}, "review"), modelText("Steered"), modelText("Finished")],
    [
      async () => {
        started.resolve();
        await release.promise;
        return modelText(JSON.stringify(scenePass));
      },
    ],
    0,
  );
  try {
    const { runtime, emit } = fixture;
    const run = runtime.dispatch(IpcMethod.RUN, sceneRun, emit);
    await started.promise;
    expect(
      await runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "scene", message: "EDITOR_INPUT" },
        emit,
      ),
    ).toEqual({ accepted: true });
    release.resolve();
    const result = await run;
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.peak).toBe(1);
    expect(fixture.requests.REVIEW_SCENE).toHaveLength(1);
    expect(
      userTexts(fixture.requests.EDITOR_TASK.at(-1) as ModelRequest)
        .join()
        .match(/EDITOR_INPUT/g),
    ).toHaveLength(1);
    expect(automaticResults(runtime, "scene")).toMatchObject([{ output: scenePass, passed: true }]);
    expect(result.scene_review).toEqual({
      report: scenePass,
      round: 1,
      stale: false,
      exhausted: false,
    });
  } finally {
    release.resolve();
    await fixture.close();
  }
});

test("scene SDK cancels the editor and reviewer during a synchronous review", async () => {
  const started = Promise.withResolvers<void>();
  const fixture = await sceneRuntime(
    [modelTool("request_review", {}, "review")],
    [
      async () =>
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(
                new TextEncoder().encode(
                  'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"PARTIAL"},"finish_reason":null}]}\n\n',
                ),
              );
            },
          }),
          { headers: { "Content-Type": "text/event-stream" } },
        ),
    ],
    0,
  );
  try {
    const { runtime, emit } = fixture;
    const run = runtime
      .dispatch(IpcMethod.RUN, sceneRun, (name, event) => {
        emit(name, event);
        if (event.event === RuntimeEvent.DELTA) started.resolve();
      })
      .catch((error: unknown) => error);
    await started.promise;
    await runtime.dispatch(IpcMethod.CANCEL, { session_id: "scene" }, emit);
    expect(await run).toBeInstanceOf(Error);
    expect(fixture.children.filter((event) => event.finished !== undefined)).toMatchObject([
      { child_id: "scene-review", finished: false },
      { child_id: "scene-review", finished: true },
    ]);
    expect(fixture.children.at(-1)).not.toHaveProperty("content");
    expect(automaticResults(runtime, "scene")).toEqual([]);
    expect(fixture.unexpected).toEqual([]);
  } finally {
    await fixture.close();
  }
});

test.each(["manim_editor", "manim_review"])(
  "scene SDK propagates %s callback failures",
  async (role) => {
    const render = modelTool("render_manim", {}, "render");
    const fixture = await sceneRuntime(
      [role === "manim_editor" ? render : modelTool("request_review", {}, "review")],
      [render],
      0,
      async (request) => {
        if (request.role !== role || request.kind !== "tool")
          throw new Error("Unexpected callback");
        throw new Error("E_RENDER_ENGINE");
      },
    );
    try {
      await expect(fixture.runtime.dispatch(IpcMethod.RUN, sceneRun, fixture.emit)).rejects.toThrow(
        "E_RENDER_ENGINE",
      );
      expect(fixture.unexpected).toEqual([]);
    } finally {
      await fixture.close();
    }
  },
);

test("parallel drafts share writes but not review snapshots", async () => {
  const started = [Promise.withResolvers<void>(), Promise.withResolvers<void>()];
  const reviewing = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const a = graph("a");
  const b = graph("b");
  const renders: string[] = [];
  const frames: string[] = [];
  const frame = {
    name: "get_video_frame",
    description: "Frame",
    parameters: {
      type: "object",
      properties: { video_number: { type: "integer" }, timestamp_ms: { type: "integer" } },
      required: ["video_number", "timestamp_ms"],
      additionalProperties: false,
    },
  };
  const frameArgs = { video_number: 1, timestamp_ms: 250 };
  const fixture = await groupRuntime(
    {
      ROOT_DRAFT: [
        modelTool("spawn_subagent", { tasks: ["DRAFT_A", "DRAFT_B"] }, "drafts"),
        async () => {
          await Promise.all(started.map((item) => item.promise));
          return modelTool("spawn_subagent", { tasks: ["DRAFT_C"] }, "full");
        },
        modelTool(frame.name, frameArgs, "frame-main"),
        modelTool("write", { path: "note_notice.md", content: "V1" }, "body"),
        modelTool("request_review", { message: "FIRST_PASS" }, "first"),
        modelTool("request_review", { message: "IGNORED_PASS" }, "duplicate"),
        modelTool("wait_subagent", {}, "draft-one"),
        modelTool("wait_subagent", {}, "draft-two"),
        modelTool("write", { path: a, content: "A2" }, "overwrite"),
        modelTool("write", { path: "note_notice.md", content: "V2" }, "revise-body"),
        async () => {
          release.resolve();
          return modelTool("wait_subagent", {}, "old-report");
        },
        modelText("STALE_FINISH"),
        modelTool("request_review", {}, "again"),
        modelTool("wait_subagent", {}, "fresh-report"),
        modelText("FINAL_DRAFT"),
      ],
      DRAFT_A: [
        async () => {
          started[0].resolve();
          await reviewing.promise;
          return modelTool("write", { path: a, content: "A1" }, "save-a");
        },
        modelTool("write", { path: "lecture_source.md", content: "DENIED" }, "deny-source"),
        modelTool(frame.name, frameArgs, "frame-child"),
        modelText("A_RESULT"),
      ],
      DRAFT_B: [
        async () => {
          started[1].resolve();
          await reviewing.promise;
          return modelTool("write", { path: b, content: "B1" }, "save-b");
        },
        modelText("B_RESULT"),
      ],
      REVIEW_FIXTURE: [
        async () => {
          reviewing.resolve();
          await release.promise;
          return modelTool("read", { path: "note_notice.md" }, "frozen");
        },
        modelText(diagramReport()),
        modelTool("read", { path: "note_notice.md" }, "refreshed"),
        modelTool("render_tikz", { name: "a" }, "render-a"),
        modelTool("render_tikz", { name: "b" }, "render-b"),
        modelText(diagramReport()),
      ],
    },
    async (request) => {
      if (request.kind !== "tool") return null;
      if (request.name === frame.name) {
        frames.push(`${request.session_id}:${request.role}`);
        expect(request.arguments.parameters).toEqual(frameArgs);
        return { content: [preview], details: frameArgs };
      }
      const file = graph((request.arguments.parameters as { name: string }).name);
      renders.push(await Bun.file(request.arguments.workspace[file]).text());
      return { content: [preview], details: { file, ok: true } };
    },
  );
  try {
    const files = await mappedNotes(fixture.root);
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "draft",
        role: "note_writer",
        files,
        readonly: review.sources,
        tools: fileTools,
        meta: { assistant, review },
        extensions: {
          tools: [renderTool, frame],
          assistant: { tools: [renderTool, frame] },
          reviewer: { tools: [renderTool] },
        },
      },
      fixture.emit,
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "draft", instruction: "ROOT_DRAFT" },
      fixture.emit,
    );
    expect(fixture.unexpected).toEqual([]);
    expect(result).toMatchObject({ final_message: "FINAL_DRAFT", review_passed: true });
    expect(fixture.value("drafts")).toEqual({ ids: ["assistant-1", "assistant-2"] });
    expect(fixture.value("full")).toEqual({ code: "capacity", available: 0 });
    expect(
      fixture.children
        .filter((event) => event.finished === false && event.role === assistant.role)
        .map((event) => event.child_id)
        .sort(),
    ).toEqual(["draft-assistant-1", "draft-assistant-2"]);
    expect(fixture.value("first")).toEqual({ id: "review", round: 1 });
    expect(fixture.value("duplicate")).toEqual(fixture.value("first"));
    expect(userTexts(fixture.requests.REVIEW_FIXTURE[0]).join()).toContain("FIRST_PASS");
    expect(userTexts(fixture.requests.REVIEW_FIXTURE[0]).join()).not.toContain("IGNORED_PASS");
    expect(fixture.tools.get("frozen")).toContain("V1");
    expect(fixture.tools.get("refreshed")).toContain("V2");
    expect(fixture.value("old-report")).toMatchObject({
      id: "review",
      run: 1,
      stale: true,
      passed: false,
      output: { correct: true },
    });
    expect(fixture.value("fresh-report")).toMatchObject({
      id: "review",
      run: 2,
      stale: false,
      passed: true,
    });
    expect(automaticResults(fixture.runtime, "draft")).toEqual([]);
    expect(
      fixture.children.filter((item) => item.role === review.role && item.finished),
    ).toMatchObject([
      { child_id: "draft-review", round: 1, stale: true },
      { child_id: "draft-review", round: 2, stale: false },
    ]);
    expect(renders).toEqual(["A2", "B1"]);
    expect(frames).toEqual(["draft:note_writer", "draft-assistant-1:note_assistant"]);
    expect(JSON.stringify(fixture.requests.DRAFT_A.at(-1))).toContain(png);
    expect(fixture.files.map((event) => event.session_id)).toEqual(Array(5).fill("draft"));
    expect(fixture.files[4]).toMatchObject({
      file: "note_notice.md",
      previous: "V1",
      content: "V2",
    });
    expect(fixture.files[0]).toMatchObject({
      file: "note_notice.md",
      previous: "Original",
      content: "V1",
    });
    expect(
      fixture.files
        .slice(1, 3)
        .map((event) => event.file)
        .sort(),
    ).toEqual([a, b]);
    expect(fixture.files[3]).toEqual({
      session_id: "draft",
      file: a,
      path: path.join(files[selector], "a.tex"),
      previous: "A1",
      content: "A2",
    });
    expect(fixture.children.some((event) => event.event === RuntimeEvent.FILE)).toBe(false);
    expect(
      fixture.children.some(
        ({ block }) => block?.id === "deny-source" && block.status === "failed",
      ),
    ).toBe(true);
    expect(JSON.stringify(fixture.children)).not.toContain(png);
    const finished = fixture.children.filter(
      (event) => event.finished && event.role === assistant.role,
    );
    expect(finished).toHaveLength(2);
    expect([fixture.value("draft-one").output, fixture.value("draft-two").output].sort()).toEqual([
      "A_RESULT",
      "B_RESULT",
    ]);
    for (const delivery of [fixture.value("draft-one"), fixture.value("draft-two")]) {
      expect(delivery).toMatchObject({ kind: "assistant", status: "completed", run: 1 });
      const event = finished.find((item) => item.child_id === `draft-${delivery.id}`);
      expect(event).toMatchObject({ session_id: "draft", content: delivery.output });
      expect(event?.block_ids?.length).toBeGreaterThan(0);
      for (const id of event?.block_ids ?? []) {
        expect(
          fixture.children.some(
            (item) =>
              item.child_id === event?.child_id &&
              item.event === RuntimeEvent.EXECUTION &&
              item.block?.id === id &&
              item.block.kind === "text",
          ),
        ).toBe(true);
      }
    }
    for (const key of ["ROOT_DRAFT", "DRAFT_A", "DRAFT_B", "REVIEW_FIXTURE"]) {
      const names = fixture.requests[key][0].tools?.map((tool) => tool.function.name) ?? [];
      for (const name of ["read", "grep", "glob", "render_tikz", "list_agents", "send_message"])
        expect(names).toContain(name);
      for (const name of ["write", "edit", frame.name])
        expect(names.includes(name)).toBe(key !== "REVIEW_FIXTURE");
      for (const name of ["spawn_subagent", "request_review", "wait_subagent"])
        expect(names.includes(name)).toBe(key === "ROOT_DRAFT");
      if (key !== "ROOT_DRAFT")
        expect(userTexts(fixture.requests[key][0]).join()).not.toContain("ROOT_DRAFT");
    }
  } finally {
    for (const barrier of [...started, reviewing, release]) barrier.resolve();
    await fixture.close();
  }
}, 15000);

test("failed assistants retain files and free capacity", async () => {
  const fixture = await groupRuntime({
    ROOT_FAILURE: [
      modelTool("spawn_subagent", { tasks: ["TASK_FAILURE"] }, "spawn-failure"),
      modelTool("wait_subagent", {}, "failure"),
      modelTool("spawn_subagent", { tasks: ["TASK_RECOVER"] }, "spawn-recover"),
      modelText("BEFORE_RESULT"),
      modelText("RECOVERED"),
    ],
    TASK_FAILURE: [
      modelTool("write", { path: "note_notice.md", content: "SAVED_V1" }, "save"),
      async () => Response.json({ error: { message: "E_PROVIDER" } }, { status: 400 }),
    ],
    TASK_RECOVER: [
      modelTool("read", { path: "note_notice.md" }, "recover"),
      modelText("RECOVERY_VALUE"),
    ],
  });
  try {
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "failure",
        role: "note_writer",
        files: await mappedNotes(fixture.root),
        tools: fileTools,
        meta: { assistant: { ...assistant, limit: 1 } },
      },
      fixture.emit,
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "failure", instruction: "ROOT_FAILURE" },
      fixture.emit,
    );
    expect(fixture.unexpected).toEqual([]);
    expect(result.final_message).toBe("RECOVERED");
    expect(fixture.files).toMatchObject([
      { session_id: "failure", content: "SAVED_V1", previous: "Original" },
    ]);
    expect(fixture.value("failure")).toMatchObject({
      id: "assistant-1",
      kind: "assistant",
      status: "failed",
      error: expect.any(String),
    });
    expect(fixture.value("spawn-recover")).toEqual({ ids: ["assistant-2"] });
    expect(fixture.tools.get("recover")).toContain("SAVED_V1");
    const last = userTexts(fixture.requests.ROOT_FAILURE[4]);
    expect(last.filter((value) => value.includes("RECOVERY_VALUE"))).toHaveLength(1);
    expect(automaticResults(fixture.runtime, "failure")).toEqual([
      {
        id: "assistant-2",
        run: 1,
        kind: "assistant",
        status: "completed",
        output: "RECOVERY_VALUE",
      },
    ]);
  } finally {
    await fixture.close();
  }
});

test("a group keeps its user models across configuration changes", async () => {
  const fixture = await groupRuntime({
    WRITE_TASK: [
      modelTool("spawn_subagent", { tasks: ["CHILD_TASK"] }, "spawn"),
      modelTool("wait_subagent", {}, "wait"),
      modelText("DONE"),
    ],
    CHILD_TASK: [modelText("DONE")],
  });
  const { runtime, emit } = fixture;
  try {
    const { definitions } = await runtime.dispatch(IpcMethod.CATALOG, {}, emit);
    const local = definitions.models.providers.local;
    await runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: {
          providers: {
            local,
            ualice_local: {
              ...local,
              models: ["writer", "helper"].map((id) => ({ ...local.models[0], id })),
            },
          },
        },
        roles: definitions.roles,
      },
      emit,
    );
    await runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "draft",
        user_id: "alice",
        role: "note_writer",
        selector: "ualice_local/writer",
        role_selectors: {
          ...definitions.roles,
          default: "ualice_local/helper",
          note_assistant: "@default",
        },
        meta: { assistant },
      },
      emit,
    );
    await runtime.dispatch(IpcMethod.CONFIGURE, definitions, emit);
    await runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      { roles: [], selectors: { default: definitions.roles.default } },
      emit,
    );
    await runtime.dispatch(IpcMethod.RUN, { session_id: "draft", instruction: "WRITE_TASK" }, emit);
    expect(fixture.requests.WRITE_TASK[0].model).toBe("writer");
    expect(fixture.requests.CHILD_TASK[0].model).toBe("helper");
    expect(fixture.value("wait")).toMatchObject({ status: "completed" });
  } finally {
    await fixture.close();
  }
});

test("user wakes an idle assistant within the writer run", async () => {
  const fixture = await groupRuntime({
    WAKE_ROOT: [
      modelTool("spawn_subagent", { tasks: ["WAKE_JOB"] }, "spawn"),
      modelTool("wait_subagent", {}, "first"),
      async () => {
        const response = await fixture.runtime.dispatch(
          IpcMethod.MESSAGE,
          { session_id: "wake-assistant-1", message: "NEXT" },
          fixture.emit,
        );
        expect(response.accepted).toBe(true);
        return modelTool("wait_subagent", {}, "second");
      },
      modelText("DONE"),
    ],
    WAKE_JOB: [modelText("ONE"), modelText("TWO")],
  });
  try {
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      { id: "wake", role: "note_writer", meta: { assistant } },
      fixture.emit,
    );
    await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "wake", instruction: "WAKE_ROOT" },
      fixture.emit,
    );
    expect(fixture.value("second")).toMatchObject({
      id: "assistant-1",
      run: 2,
      status: "completed",
    });
    expect(
      (
        await fixture.runtime.dispatch(
          IpcMethod.MESSAGE,
          { session_id: "wake-assistant-1", message: "LATE" },
          fixture.emit,
        )
      ).accepted,
    ).toBe(false);
  } finally {
    await fixture.close();
  }
});

test("only authorized writers can delegate", async () => {
  const fixture = await groupRuntime({
    CHUNK_JOB: [modelText("C")],
    ASK_JOB: [modelText("A")],
    SOLO_JOB: [modelText("S")],
    REVIEW_JOB: [
      modelTool("request_review", {}, "solo-review"),
      modelText("PENDING"),
      modelText("DONE"),
    ],
    REVIEW_FIXTURE: [modelText(diagramReport())],
  });
  try {
    for (const [id, role, limit] of [
      ["CHUNK_JOB", "note_chunk", 2],
      ["ASK_JOB", "ask_research", 2],
      ["SOLO_JOB", "note_writer", 0],
      ["REVIEW_JOB", "note_writer", 0],
    ] as const) {
      const gated = id === "REVIEW_JOB";
      await fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id,
          role,
          files: gated ? await mappedNotes(fixture.root) : {},
          meta: { assistant: { ...assistant, limit }, ...(gated && { review }) },
        },
        fixture.emit,
      );
      await fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: id, instruction: id },
        fixture.emit,
      );
      const tools = fixture.requests[id][0].tools?.map((item) => item.function.name) ?? [];
      expect(tools).not.toContain("spawn_subagent");
      for (const name of ["request_review", "wait_subagent", "list_agents", "send_message"]) {
        expect(tools.includes(name)).toBe(gated);
      }
    }
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.value("solo-review")).toEqual({ id: "review", round: 1 });
    expect(fixture.requests.REVIEW_JOB).toHaveLength(3);
    expect(automaticResults(fixture.runtime, "REVIEW_JOB")).toMatchObject([
      {
        id: "review",
        run: 1,
        kind: "review",
        status: "completed",
        output: JSON.parse(diagramReport()),
        stale: false,
        passed: true,
      },
    ]);
    expect(fixture.children.filter((event) => event.finished)).toMatchObject([
      { session_id: "REVIEW_JOB", role: review.role, round: 1, stale: false },
    ]);
  } finally {
    await fixture.close();
  }
});

test("local addresses isolate simultaneous writers", async () => {
  const otherStarted = Promise.withResolvers<void>();
  const otherRelease = Promise.withResolvers<void>();
  const waiting = Promise.withResolvers<void>();
  const peerReady = Promise.withResolvers<void>();
  const waitingForPeer = Promise.withResolvers<void>();
  const xWaiting = Promise.withResolvers<void>();
  const replied = Promise.withResolvers<void>();
  const broadcast = Promise.withResolvers<void>();
  const fixture = await groupRuntime({
    OWNER_A: [
      modelTool("spawn_subagent", { tasks: ["PEER_X", "PEER_Y"] }, "pair"),
      modelTool("list_agents", {}, "members"),
      modelTool("send_message", { to: "owner-b-assistant-1", message: "MAIL_BLOCKED" }, "external"),
      modelTool("read", { path: "history://owner-b-assistant-1" }, "foreign-history"),
      modelTool("read", { path: "agent://owner-b-assistant-1" }, "foreign-result"),
      modelTool("send_message", { to: "assistant-1", message: "MAIL_MX" }, "mx"),
      modelTool("wait_subagent", {}, "mail-wait"),
      modelTool("wait_subagent", {}, "finished-y"),
      async () => {
        await xWaiting.promise;
        return modelTool("send_message", { to: "all", message: "MAIL_ALL" }, "all");
      },
      modelTool("wait_subagent", {}, "finished-x"),
      modelTool("wait_subagent", {}, "empty"),
      modelText("A_END"),
    ],
    PEER_X: [
      async () => {
        await waiting.promise;
        return modelTool("list_agents", {}, "x-members");
      },
      modelTool("send_message", { to: "main", message: "MAIL_XM" }, "xm"),
      modelTool("send_message", { to: "assistant-2", message: "MAIL_XY" }, "xy"),
      async () => {
        peerReady.resolve();
        await replied.promise;
        return modelTool("list_agents", {}, "x-after-reply");
      },
      async () => {
        xWaiting.resolve();
        await broadcast.promise;
        return modelTool("list_agents", {}, "x-broadcast");
      },
      modelText("X_END"),
    ],
    PEER_Y: [
      async () => {
        await peerReady.promise;
        return modelTool("list_agents", {}, "y-members");
      },
      async () => {
        await waitingForPeer.promise;
        return modelTool("send_message", { to: "all", message: "MAIL_QUIET" }, "quiet");
      },
      modelTool("send_message", { to: "assistant-1", message: "MAIL_YX" }, "yx"),
      async () => {
        replied.resolve();
        return modelText("Y_END");
      },
    ],
    OWNER_B: [
      modelTool("spawn_subagent", { tasks: ["PEER_Z"] }, "other"),
      modelTool("wait_subagent", {}, "finished-z"),
      modelText("B_END"),
    ],
    PEER_Z: [
      async () => {
        otherStarted.resolve();
        await otherRelease.promise;
        return modelTool("list_agents", {}, "z-members");
      },
      modelText("Z_END"),
    ],
  });
  const failed: string[] = [];
  function emit(name: RuntimeEvent, data: RuntimeEventData) {
    fixture.emit(name, data);
    if (
      name === RuntimeEvent.EXECUTION &&
      data.block?.status === "failed" &&
      data.block.kind === "tool"
    )
      failed.push(data.block.id);
    if (name === RuntimeEvent.TOOL_CALL && data.tool_call_id === "mail-wait") waiting.resolve();
    if (name === RuntimeEvent.TOOL_CALL && data.tool_call_id === "finished-y")
      waitingForPeer.resolve();
    if (name === RuntimeEvent.TOOL_RESULT && data.tool_call_id === "all") broadcast.resolve();
  }
  let other: Promise<unknown> | undefined;
  try {
    for (const id of ["owner-a", "owner-b"]) {
      await fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id,
          role: "note_writer",
          class_id: "same",
          tools: fileTools,
          meta: { assistant },
        },
        emit,
      );
    }
    other = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "owner-b", instruction: "OWNER_B" },
      emit,
    );
    await otherStarted.promise;
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "owner-a", instruction: "OWNER_A" },
      emit,
    );
    otherRelease.resolve();
    expect(await other).toMatchObject({ final_message: "B_END" });
    expect(result.final_message).toBe("A_END");
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.value("members")).toEqual({
      self: "main",
      agents: [
        { id: "main", role: "note_writer", active: true },
        { id: "assistant-1", role: assistant.role, active: true },
        { id: "assistant-2", role: assistant.role, active: true },
      ],
    });
    expect(fixture.value("x-members").self).toBe("assistant-1");
    expect(fixture.value("y-members").self).toBe("assistant-2");
    expect(fixture.value("z-members").agents).toHaveLength(2);
    expect(fixture.value("external")).toEqual({ code: "unknown_agent" });
    for (const id of ["foreign-history", "foreign-result"]) expect(failed).toContain(id);
    expect(fixture.value("mail-wait")).toEqual({
      from: "assistant-1",
      to: "main",
      message: "MAIL_XM",
    });
    expect(fixture.value("finished-y")).toMatchObject({ id: "assistant-2", output: "Y_END" });
    expect(fixture.value("finished-x")).toMatchObject({ id: "assistant-1", output: "X_END" });
    expect(fixture.value("finished-z")).toMatchObject({ id: "assistant-1", output: "Z_END" });
    expect(fixture.value("empty")).toEqual({ pending: false });
    for (const [key, expected] of Object.entries({
      PEER_X: ["MAIL_MX", "MAIL_QUIET", "MAIL_YX", "MAIL_ALL"],
      PEER_Y: ["MAIL_XY"],
      OWNER_A: ["MAIL_QUIET"],
      PEER_Z: [],
      OWNER_B: [],
    })) {
      const received = fixture.requests[key]
        .flatMap(userTexts)
        .flatMap((item) => item.match(/MAIL_[A-Z]+/g) ?? []);
      expect(received).toEqual(expected);
    }
    expect(fixture.children.filter((event) => event.finished)).toHaveLength(3);
  } finally {
    for (const barrier of [
      otherRelease,
      waiting,
      waitingForPeer,
      peerReady,
      replied,
      xWaiting,
      broadcast,
    ])
      barrier.resolve();
    try {
      await other;
    } finally {
      await fixture.close();
    }
  }
}, 15000);

test("review mail resumes one assistant and preserves published runs", async () => {
  const first = Promise.withResolvers<void>();
  const resume = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const secondMail = Promise.withResolvers<void>();
  const collected = Promise.withResolvers<void>();
  const published = Promise.withResolvers<void>();
  const long = `${"X".repeat(INLINE_OUTPUT_CHARS)}TAIL_A`;
  const report = {
    correct: false,
    confidence: 1,
    explanation: "R".repeat(INLINE_OUTPUT_CHARS),
    findings: [
      {
        title: "F1",
        body: "B1",
        confidence: 1,
        priority: 1,
        file_path: "note_notice.md",
        line_start: 1,
        line_end: 1,
      },
    ],
  };
  const fixture = await groupRuntime({
    OWNER_INSPECT: [
      modelTool("spawn_subagent", { tasks: ["WORK_INSPECT"] }, "worker"),
      async () => {
        await first.promise;
        return modelTool("read", { path: "agent://assistant-1" }, "initial-progress");
      },
      modelTool("read", { path: "history://assistant-1" }, "initial-history"),
      modelTool("read", { path: "history://assistant-1?detail=result:normal" }, "detailed-history"),
      async () => {
        release.resolve();
        return modelTool("wait_subagent", {}, "long-answer");
      },
      modelTool("request_review", {}, "review-start"),
      async () => {
        await resume.promise;
        return modelTool("read", { path: "agent://assistant-1" }, "resumed-progress");
      },
      modelTool("spawn_subagent", { tasks: ["OVER_LIMIT"] }, "busy"),
      modelTool("read", { path: "agent://assistant-1?run=1" }, "old-answer"),
      modelTool("send_message", { to: "assistant-1", message: "SECOND_MAIL" }, "second-mail"),
      async () => {
        secondMail.resolve();
        return modelTool("wait_subagent", {}, "resumed-answer");
      },
      async () => {
        await published.promise;
        return modelTool("read", { path: "agent://review?run=1" }, "full-report");
      },
      modelTool("request_review", {}, "unread"),
      modelTool("wait_subagent", {}, "long-report"),
      modelTool("read", { path: "history://" }, "retained"),
      modelTool("read", { path: "history://assistant-1?turns=-1&budget=1000" }, "latest-history"),
      modelTool("read", { path: "agent://assistant-1" }, "latest-answer"),
      modelTool("request_review", {}, "repeat"),
      modelTool("wait_subagent", {}, "short-report"),
      modelTool("read", { path: "agent://review/findings/0?run=1" }, "old-finding"),
      modelTool("read", { path: "agent://review/correct" }, "latest-verdict"),
      modelTool("send_message", { to: "review", message: "NO_WAKE" }, "inactive"),
      modelTool("wait_subagent", {}, "drained"),
      modelText("INSPECTED"),
    ],
    WORK_INSPECT: [
      modelTool("read", { path: "note_notice.md" }, "worker-source"),
      async () => {
        first.resolve();
        await release.promise;
        return modelText(long);
      },
      async () => {
        resume.resolve();
        await secondMail.promise;
        return modelTool("list_agents", {}, "resumed-members");
      },
      modelTool("send_message", { to: "review", message: "WORKER_REPLY" }, "reply"),
      modelText("SHORT_ANSWER"),
    ],
    REVIEW_FIXTURE: [
      modelDelta(
        {
          tool_calls: ["REVIEW_MAIL", "REVIEW_DETAIL"].map((message, index) => ({
            index,
            id: `resume-${index}`,
            type: "function",
            function: {
              name: "send_message",
              arguments: JSON.stringify({ to: "assistant-1", message }),
            },
          })),
        },
        "tool_calls",
      ),
      async () => {
        await collected.promise;
        return modelTool("read", { path: "agent://assistant-1" }, "reviewer-read");
      },
      modelText(JSON.stringify(report)),
      modelText(diagramReport()),
    ],
  });
  try {
    const files = await mappedNotes(fixture.root);
    await Bun.write(files["note_notice.md"], "SOURCE_FIXTURE");
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "inspect",
        role: "note_writer",
        files,
        tools: fileTools,
        meta: { assistant: { ...assistant, limit: 1 }, review },
      },
      fixture.emit,
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "inspect", instruction: "OWNER_INSPECT" },
      (name, event) => {
        fixture.emit(name, event);
        if (name === RuntimeEvent.TOOL_RESULT && event.tool_call_id === "resumed-answer")
          collected.resolve();
        if (name === RuntimeEvent.SUBAGENT && event.finished && event.round === 1)
          published.resolve();
      },
    );
    expect(result.final_message).toBe("INSPECTED");
    expect(fixture.unexpected).toEqual([]);
    expect(fixture.value("initial-progress")).toMatchObject({
      active: true,
      run: 1,
      calls: ["read"],
    });
    expect(fixture.tools.get("initial-history")).toContain("WORK_INSPECT");
    expect(fixture.tools.get("initial-history")).not.toContain("SOURCE_FIXTURE");
    expect(fixture.tools.get("detailed-history")).toContain("SOURCE_FIXTURE");
    expect(fixture.value("long-answer")).toMatchObject({
      id: "assistant-1",
      run: 1,
      url: "agent://assistant-1?run=1",
      preview: expect.any(String),
    });
    expect(fixture.value("long-answer")).not.toHaveProperty("output");
    expect(fixture.value("resumed-progress")).toMatchObject({
      active: true,
      run: 2,
      previous: { run: 1, output: long },
    });
    expect(fixture.value("busy")).toEqual({ code: "capacity", available: 0 });
    expect(fixture.tools.get("old-answer")).toBe(long);
    expect(fixture.value("resumed-members").agents).toContainEqual({
      id: "review",
      role: review.role,
      active: true,
    });
    expect(fixture.value("resumed-answer")).toMatchObject({
      id: "assistant-1",
      run: 2,
      output: "SHORT_ANSWER",
    });
    for (const id of ["reviewer-read", "latest-answer"])
      expect(fixture.tools.get(id)).toBe("SHORT_ANSWER");
    expect(fixture.value("long-report")).toMatchObject({
      kind: "review",
      run: 1,
      status: "completed",
      correct: false,
      findings: 1,
      passed: false,
      stale: false,
      url: "agent://review?run=1",
    });
    expect(fixture.value("long-report")).not.toHaveProperty("output");
    expect(fixture.value("full-report")).toEqual(report);
    expect(fixture.value("unread")).toEqual({ id: "review", round: 1 });
    expect(fixture.value("short-report")).toMatchObject({
      run: 2,
      passed: true,
      output: JSON.parse(diagramReport()),
    });
    expect(fixture.value("old-finding")).toEqual(report.findings[0]);
    expect(fixture.value("latest-verdict")).toBe(true);
    expect(fixture.value("inactive")).toEqual({ code: "inactive" });
    expect(fixture.value("drained")).toEqual({ pending: false });
    expect(fixture.value("retained")).toMatchObject([
      { id: "main" },
      { id: "assistant-1", active: false, run: 2 },
      { id: "review", active: false, run: 1 },
    ]);
    expect(fixture.tools.get("latest-history")).toContain("SHORT_ANSWER");
    // Synthetic mail continues the same user turn.
    expect(fixture.tools.get("latest-history")).toContain("REVIEW_MAIL");
    const worker = fixture.requests.WORK_INSPECT;
    expect(worker).toHaveLength(5);
    expect(
      worker[2].messages.some(
        (message) =>
          message.role === "assistant" && JSON.stringify(message.content).includes("TAIL_A"),
      ),
    ).toBe(true);
    expect(userTexts(worker[2]).join()).toContain("REVIEW_MAIL");
    expect(
      worker
        .slice(2)
        .flatMap(userTexts)
        .join()
        .match(/REVIEW_DETAIL/g),
    ).toHaveLength(1);
    expect(userTexts(worker[3]).join()).toContain("SECOND_MAIL");
    expect(automaticResults(fixture.runtime, "inspect")).toEqual([]);
    expect(userTexts(fixture.requests.REVIEW_FIXTURE[2]).join()).toContain("WORKER_REPLY");
    expect(
      fixture.children.filter(
        (event) => event.finished && event.child_id === "inspect-assistant-1",
      ),
    ).toHaveLength(2);
    await fixture.runtime.dispatch(
      IpcMethod.CLOSE_SESSION,
      { session_id: "inspect" },
      fixture.emit,
    );
    for (const session_id of ["inspect-assistant-1", "inspect-review"]) {
      await expect(
        fixture.runtime.dispatch(
          IpcMethod.RUN,
          { session_id, instruction: "NO_WAKE" },
          fixture.emit,
        ),
      ).rejects.toThrow(Error);
    }
  } finally {
    for (const barrier of [first, release, resume, secondMail, collected, published])
      barrier.resolve();
    await fixture.close();
  }
}, 15000);

test.each([true, false])("stop during child creation or generation (%s)", async (opening) => {
  const ready = Promise.withResolvers<void>();
  const streams = new Set<string>();
  async function hold() {
    return new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"PARTIAL"},"finish_reason":null}]}\n\n',
            ),
          );
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  }
  const fixture = await groupRuntime({
    STOP_JOB: [
      modelTool("spawn_subagent", { tasks: ["STOP_WORK"] }, "start-work"),
      modelTool("request_review", {}, "start-review"),
      modelTool("wait_subagent", {}, "stop-wait"),
    ],
    STOP_WORK: [hold],
    REVIEW_FIXTURE: [hold],
  });
  try {
    const session_id = "cancel-group";
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: session_id,
        role: "note_writer",
        files: await mappedNotes(fixture.root),
        tools: fileTools,
        meta: { assistant, review },
      },
      fixture.emit,
    );
    const run = fixture.runtime
      .dispatch(IpcMethod.RUN, { session_id, instruction: "STOP_JOB" }, (name, event) => {
        fixture.emit(name, event);
        if (name !== RuntimeEvent.SUBAGENT) return;
        if (event.event === RuntimeEvent.DELTA && event.child_id) streams.add(event.child_id);
        if (opening ? event.finished === false : streams.size === 2) ready.resolve();
      })
      .catch((error: unknown) => error);
    await ready.promise;
    await fixture.runtime.dispatch(IpcMethod.CANCEL, { session_id }, fixture.emit);
    expect(await run).toBeInstanceOf(Error);
    const ids = ["cancel-group-assistant-1"];
    if (!opening) {
      ids.push("cancel-group-review");
      expect([...streams].sort()).toEqual(ids);
    }
    for (const child_id of ids) {
      const events = fixture.children.filter((event) => event.child_id === child_id);
      expect(
        events.flatMap((event) => (event.finished === undefined ? [] : [event.finished])),
      ).toEqual([false, true]);
      expect(events.at(-1)).not.toHaveProperty("content");
      if (opening)
        expect(events.some((event) => event.event === RuntimeEvent.RUN_READY)).toBe(false);
    }
    expect(automaticResults(fixture.runtime, session_id)).toEqual([]);
    for (const child of ids) {
      // biome-ignore lint/complexity/useLiteralKeys: An idle child also rejects messages. Check that cancellation removed the session.
      expect(fixture.runtime["sessions"].has(child)).toBe(false);
    }
    await fixture.runtime.dispatch(IpcMethod.CLOSE_SESSION, { session_id }, fixture.emit);
    for (const child of ids) {
      expect(
        await fixture.runtime.dispatch(
          IpcMethod.MESSAGE,
          { session_id: child, message: "LATE" },
          fixture.emit,
        ),
      ).toMatchObject({ accepted: false });
    }
    expect(fixture.files).toEqual([]);
    expect(fixture.unexpected).toEqual([]);
  } finally {
    await fixture.close();
  }
});

test("reviewer renders changed diagrams and carries a failed render across text edits", async () => {
  const a = graph("a");
  const b = graph("b");
  const writer = [
    modelTool("render_tikz", { name: "b" }, "writer-b"),
    modelTool("request_review", {}, "r1"),
    modelTool("wait_subagent", {}, "wait-r1"),
    modelTool("write", { path: "note_notice.md", content: "Text" }, "text"),
    modelTool("request_review", {}, "r2"),
    modelTool("wait_subagent", {}, "wait-r2"),
    modelTool("write", { path: b, content: "Repaired" }, "repair"),
    modelTool("request_review", {}, "r3"),
    modelTool("wait_subagent", {}, "wait-r3"),
    modelTool("read", { path: a }, "read-a"),
    modelTool(
      "edit",
      { input: `*** Begin Patch\n[${a}#${hashlineFileHash("A")}]\nREM\n*** End Patch` },
      "remove-a",
    ),
    modelTool("request_review", {}, "r4"),
    modelTool("wait_subagent", {}, "wait-r4"),
    modelText("Done"),
  ];
  const reviewer = [
    modelTool("render_tikz", { name: "a" }, "review-a"),
    modelText(diagramReport()),
    modelTool("render_tikz", { name: "b" }, "review-b"),
    modelText(diagramReport("b", 1)),
    modelText(diagramReport("b")),
    modelText(diagramReport()),
    modelText(diagramReport("b")),
    modelTool("render_tikz", { name: "b" }, "review-repair"),
    modelText(diagramReport("a", 1)),
    modelText(diagramReport()),
  ];
  const renders: string[] = [];
  const rounds: number[] = [];
  const passed: boolean[] = [];
  const hooks: CompletionCallbackRequest[] = [];
  const fixture = await localRuntime(
    (body) => {
      const calls = JSON.stringify(body.messages).includes("GRAPH_REVIEW") ? reviewer : writer;
      return calls.length
        ? sse(String(calls.shift()))
        : Response.json({ error: { message: "Unexpected turn" } }, { status: 400 });
    },
    async (request) => {
      if (request.kind === "completion_hook") hooks.push(structuredClone(request));
      if (request.kind !== "tool") return null;
      const file = graph((request.arguments.parameters as { name: string }).name);
      const source = await Bun.file(request.arguments.workspace[file]).text();
      renders.push(`${request.role}:${source}`);
      const ok = source !== "Broken";
      return {
        content: ok
          ? [{ type: "text", text: "Rendered" }, preview]
          : [{ type: "text", text: "Failed" }],
        details: { file, ok },
        isError: !ok,
      };
    },
  );
  try {
    const files = await mappedNotes(fixture.root);
    await Bun.write(path.join(files[selector], "a.tex"), "A");
    await Bun.write(path.join(files[selector], "b.tex"), "Broken");
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "diagrams",
        role: "note_writer",
        files,
        readonly: reviewScope.sources,
        tools: [WorkspaceTool.WRITE, WorkspaceTool.READ, WorkspaceTool.EDIT],
        extensions: {
          tools: [renderTool],
          reviewer: { tools: [renderTool], completion_hooks: [hook] },
        },
        meta: {
          review: { ...reviewScope, prompt: "Review", system: "GRAPH_REVIEW", maxRounds: 0 },
        },
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "diagrams", instruction: "Write" },
      (name, event) => {
        if (name === RuntimeEvent.SUBAGENT && event.finished) rounds.push(Number(event.round));
        if (name === RuntimeEvent.TOOL_RESULT && event.name === "wait_subagent") {
          const block = (event.result as { content: { text: string }[] }).content[0];
          passed.push(JSON.parse(block.text).passed);
        }
      },
    );
    expect(result.final_message).toBe("Done");
    expect(rounds).toEqual([1, 2, 3, 4]);
    expect(passed).toEqual([false, false, false, true]);
    expect(renders).toEqual([
      "note_writer:Broken",
      "note_review:A",
      "note_review:Broken",
      "note_review:Repaired",
    ]);
    expect(hooks.map((request) => request.arguments.tool_calls.length)).toEqual([
      1, 2, 2, 0, 0, 1, 0,
    ]);
    expect(JSON.stringify(hooks)).not.toContain(png);
    const first = hooks[0].arguments.workspace;
    const last = hooks[hooks.length - 1].arguments.workspace;
    expect(first[a]).toBeDefined();
    expect(last[a]).toBeUndefined();
    expect(await Bun.file(first[a]).exists()).toBe(false);
    expect(await Bun.file(last[b]).text()).toBe("Repaired");
  } finally {
    await fixture.close();
  }
});

test("writer cannot complete before a passing review", async () => {
  let writerCalls = 0;
  let reviewerCalls = 0;
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("REQUIRED_REVIEW")) {
      ++reviewerCalls;
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "Checked",
            confidence: 1,
            findings: [],
          }),
          reportedUsage,
        ),
      );
    }
    ++writerCalls;
    if (writerCalls === 1) return sse(modelText("Premature completion", reportedUsage));
    if (writerCalls === 2) {
      return sse(modelTool("request_review", {}, "required-review"));
    }
    if (writerCalls === 3) return sse(modelTool("wait_subagent", {}, "required-result"));
    return sse(modelText("Reviewed completion", reportedUsage));
  });
  try {
    const files = await mappedNotes(fixture.root);
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "required",
        class_id: "review-class",
        role: "note_writer",
        files,
        meta: {
          review: { system: "REQUIRED_REVIEW", prompt: "Review", maxRounds: 1, ...reviewScope },
        },
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      {
        session_id: "required",
        instruction: "Write notes",
      },
      () => {},
    );
    expect(result).toHaveProperty("final_message", "Reviewed completion");
    expect(result).toHaveProperty("review_passed", true);
    expect(reviewerCalls).toBe(1);
  } finally {
    await fixture.close();
  }
});

test.each([false, undefined])(
  "last review distinguishes rejection from failure (%s)",
  async (correct) => {
    const events: RuntimeEventData[] = [];
    const deliveries: unknown[] = [];
    let writerCalls = 0;
    const fixture = await localRuntime((body) => {
      if (JSON.stringify(body.messages).includes("REJECT_REVIEW")) {
        if (correct === undefined)
          return Response.json({ error: { message: "Reviewer unavailable" } }, { status: 400 });
        return sse(
          modelText(
            JSON.stringify({ correct, explanation: "Fix notes", confidence: 1, findings: [] }),
          ),
        );
      }
      ++writerCalls;
      if (writerCalls === 1) return sse(modelTool("request_review", {}, "review-rejected"));
      if (writerCalls === 2) return sse(modelTool("wait_subagent", {}, "rejected-result"));
      if (correct === false) {
        if (writerCalls === 3)
          return sse(modelTool("write", { path: "note_notice.md", content: "Revision" }, "revise"));
        if (writerCalls === 4) return sse(modelTool("request_review", {}, "extra-review"));
      }
      return sse(modelText("Final revision"));
    });
    try {
      const files: Record<string, string> = {};
      for (const name of [
        "lecture_source.md",
        "note_knowledge.md",
        "note_gossip.md",
        "note_notice.md",
      ]) {
        files[name] = path.join(fixture.root, name);
        await Bun.write(files[name], "Notes");
      }
      await fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id: "rejected",
          tools: [WorkspaceTool.WRITE],
          files,
          meta: {
            review: { system: "REJECT_REVIEW", prompt: "Review", maxRounds: 1, ...reviewScope },
          },
        },
        () => {},
      );
      const run = fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: "rejected", instruction: "Write notes" },
        (name, data) => {
          if (
            name === RuntimeEvent.TOOL_RESULT &&
            (data.name === "request_review" || data.name === "wait_subagent")
          ) {
            const block = (data.result as { content: { text: string }[] }).content[0];
            deliveries.push(JSON.parse(block.text));
          }
          if (name === RuntimeEvent.SUBAGENT && typeof data.finished === "boolean")
            events.push(data);
        },
      );
      if (correct === undefined) {
        await expect(run).rejects.toThrow(Error);
        expect(deliveries).toMatchObject([
          { id: "review", round: 1 },
          { status: "failed", passed: false, error: expect.any(String) },
        ]);
      } else {
        expect(await run).toMatchObject({ review_passed: true, final_message: "Final revision" });
        expect(deliveries).toMatchObject([
          { id: "review", round: 1 },
          {
            id: "review",
            run: 1,
            kind: "review",
            status: "completed",
            passed: true,
            output: { correct: false },
            stale: false,
            exhausted: true,
          },
          { passed: true, exhausted: true },
        ]);
      }
      expect(events.map((event) => event.finished)).toEqual([false, true]);
      if (correct === undefined) expect(events[1]).not.toHaveProperty("content");
      else expect(JSON.parse(String(events[1]?.content)).correct).toBe(false);
    } finally {
      await fixture.close();
    }
  },
);

test("an accepted review survives a harmless user message", async () => {
  const writerStarted = Promise.withResolvers<void>();
  let reviews = 0;
  let writers = 0;
  const projected: RuntimeCallback = async ({ role, session_id }) => {
    if (session_id === "accepted-review") {
      expect(role).toBe("note_review");
      return "REVIEW_CONTEXT";
    }
    expect(session_id).toBe("accepted");
    expect(role).toBe("note_writer");
    return "WRITER_CONTEXT";
  };
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("ACCEPTED_REVIEW")) {
      expect(JSON.stringify(body.messages)).toContain("REVIEW_CONTEXT");
      expect(JSON.stringify(body.messages)).not.toContain("WRITER_CONTEXT");
      ++reviews;
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "Checked",
            confidence: 1,
            findings: [],
          }),
        ),
      );
    }
    const payload = JSON.stringify(body.messages);
    expect(payload.match(/WRITER_CONTEXT/g)).toHaveLength(1);
    expect(payload).not.toContain("REVIEW_CONTEXT");
    ++writers;
    if (writers === 1) return sse(modelTool("request_review", {}, "accepted-review"));
    if (writers === 2) return sse(modelTool("wait_subagent", {}, "accepted-result"));
    if (writers === 3)
      return new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(
              new TextEncoder().encode(
                'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"Finishing"},"finish_reason":null}]}\n\n',
              ),
            );
            writerStarted.resolve();
          },
        }),
        { headers: { "Content-Type": "text/event-stream" } },
      );
    expect(userTexts(body).at(-1)).toBe(nativeSteeringText("Keep the accepted notes unchanged"));
    expect(payload.match(/Keep the accepted notes unchanged/g)).toHaveLength(1);
    return sse(modelText("Finished"));
  }, projected);
  try {
    const files = await mappedNotes(fixture.root);
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "accepted",
        role: "note_writer",
        extensions: { context: true, reviewer: { context: true } },
        files,
        meta: {
          review: { system: "ACCEPTED_REVIEW", prompt: "Review", maxRounds: 1, ...reviewScope },
        },
      },
      () => {},
    );
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      {
        session_id: "accepted",
        instruction: "Review notes",
      },
      () => {},
    );
    await writerStarted.promise;
    expect(reviews).toBe(1);
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        {
          session_id: "accepted",
          message: "Keep the accepted notes unchanged",
        },
        () => {},
      ),
    ).toEqual({ accepted: true });
    expect(await run).toMatchObject({ final_message: "Finished", review_passed: true });
    expect(reviews).toBe(1);
    expect(writers).toBe(4);
  } finally {
    await fixture.close();
  }
});

test("message admitted during the final review check is delivered", async () => {
  let writers = 0;
  let reviews = 0;
  const delivered: string[] = [];
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("LATE_REVIEW")) {
      ++reviews;
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "Checked",
            confidence: 1,
            findings: [],
          }),
        ),
      );
    }
    ++writers;
    const last = taskWithoutReminder(userTexts(body).at(-1) ?? "");
    if (last === "Late message") {
      delivered.push(last);
      return sse(modelText("Delivered"));
    }
    if (writers === 1) return sse(modelTool("request_review", {}, "late-review"));
    if (writers === 2) return sse(modelTool("wait_subagent", {}, "late-result"));
    return sse(modelText("Reviewed"));
  });
  try {
    const files = await mappedNotes(fixture.root);
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "late",
        files,
        meta: { review: { system: "LATE_REVIEW", prompt: "Review", maxRounds: 1, ...reviewScope } },
      },
      () => {},
    );
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: Session creation above installs the configured review gate.
    const conversation = fixture.runtime["sessions"].get("late")!;
    const flush = conversation.flush;
    let injected = false;
    conversation.flush = async () => {
      await flush();
      if (!injected && writers >= 3) {
        injected = true;
        expect(
          await fixture.runtime.dispatch(
            IpcMethod.MESSAGE,
            { session_id: "late", message: "Late message" },
            () => {},
          ),
        ).toEqual({ accepted: true });
      }
    };
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "late", instruction: "Review notes" },
      () => {},
    );
    expect(injected).toBe(true);
    expect(delivered).toEqual(["Late message"]);
    expect(result).toMatchObject({ final_message: "Delivered", review_passed: true });
    expect(reviews).toBe(1);
    expect(writers).toBeGreaterThan(1);
  } finally {
    await fixture.close();
  }
});

for (const exhausted of [false, true]) {
  test(`board SDK loop ${exhausted ? "exhaustion" : "recovery"} keeps failed text private`, async () => {
    let requests = 0;
    const loop = String.raw`\lambda_1 = \frac{1-\lambda\beta}{1-\lambda}\quad \rho=\lambda_1-\gamma^2`;
    const env = await localRuntime(() => {
      ++requests;
      return sse(modelText(exhausted || requests === 1 ? loop.repeat(40) : "Complete board"));
    });
    const events: { name: RuntimeEvent; data: RuntimeEventData }[] = [];
    try {
      const result = await env.runtime.dispatch(
        IpcMethod.GENERATE,
        {
          board_recognition: true,
          messages: [
            {
              role: "user",
              content: [
                { type: "text", text: "Read board" },
                { type: "image_url", image_url: { url: "data:image/png;base64,AA==" } },
              ],
            },
          ],
        },
        (name, data) => events.push({ name, data }),
      );
      expect(requests).toBe(2);
      const failed = exhausted;
      expect(result).toHaveProperty("content", failed ? "" : "Complete board");
      if (failed) expect(result).toHaveProperty("error.code", "thinking_loop");
      expect(
        events
          .filter((event) => event.name === RuntimeEvent.LLM_DELTA)
          .map((event) => event.data.text),
      ).toEqual(failed ? [] : ["Complete board"]);
    } finally {
      await env.close();
    }
  });
}

test("ordinary provider errors do not become loop retries", async () => {
  let requests = 0;
  const events: { name: RuntimeEvent; data: RuntimeEventData }[] = [];
  const env = await localRuntime(() => {
    ++requests;
    return new Response(
      JSON.stringify({
        error: { message: "Invalid board request", type: "invalid_request_error" },
      }),
      {
        status: 400,
        headers: { "Content-Type": "application/json" },
      },
    );
  });
  try {
    await expect(
      env.runtime.dispatch(
        IpcMethod.GENERATE,
        {
          board_recognition: true,
          messages: [
            {
              role: "user",
              content: [
                { type: "text", text: "Read board" },
                { type: "image_url", image_url: { url: "data:image/png;base64,AA==" } },
              ],
            },
          ],
        },
        (name, data) => events.push({ name, data }),
      ),
    ).rejects.toThrow(Error);
    expect(requests).toBe(1);
    expect(events.filter((event) => event.name === RuntimeEvent.LLM_DELTA)).toEqual([]);
    expect(
      events
        .filter((event) => event.name === RuntimeEvent.LLM_ATTEMPT)
        .map((event) => event.data.outcome),
    ).toEqual(["error"]);
  } finally {
    await env.close();
  }
});

test("non-board generation preserves streamed deltas", async () => {
  const encoder = new TextEncoder();
  const first = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const env = await localRuntime(
    () =>
      new Response(
        new ReadableStream({
          async start(controller) {
            controller.enqueue(
              encoder.encode(
                'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"First "},"finish_reason":null}]}\n\n',
              ),
            );
            await release.promise;
            controller.enqueue(encoder.encode(modelText("second")));
            controller.close();
          },
        }),
        { headers: { "Content-Type": "text/event-stream" } },
      ),
  );
  const deltas: (string | undefined)[] = [];
  const attempts: RuntimeEventData[] = [];
  try {
    const result = env.runtime.dispatch(
      IpcMethod.GENERATE,
      {
        role: "note_writer",
        messages: [
          {
            role: "user",
            content: [
              { type: "text", text: "Write notes" },
              { type: "image_url", image_url: { url: "data:image/png;base64,AA==" } },
            ],
          },
        ],
      },
      (name, data) => {
        if (name === RuntimeEvent.LLM_DELTA) {
          deltas.push(data.text);
          first.resolve();
        }
        if (name === RuntimeEvent.LLM_ATTEMPT) attempts.push(data);
      },
    );
    await first.promise;
    expect(deltas).toEqual(["First "]);
    release.resolve();
    expect(await result).toHaveProperty("content", "First second");
    expect(deltas).toEqual(["First ", "second"]);
    expect(attempts).toEqual([]);
  } finally {
    release.resolve();
    await env.close();
  }
});

for (const [status, message, recoverable] of [
  [503, "Recognition service unavailable", true],
  [401, "Invalid API key", false],
  [429, "Insufficient credits. Add more credit to continue.", false],
] as const) {
  test(`board generation handles provider HTTP ${status}`, async () => {
    const env = await localRuntime(() =>
      Response.json({ error: { message } }, { status, headers: { "x-should-retry": "false" } }),
    );
    try {
      const result = env.runtime.dispatch(
        IpcMethod.GENERATE,
        {
          board_recognition: true,
          messages: [
            {
              role: "user",
              content: [{ type: "image_url", image_url: { url: "data:image/png;base64,AA==" } }],
            },
          ],
        },
        () => {},
      );
      if (recoverable) {
        expect(await result).toMatchObject({
          content: "",
          error: { code: "transient_provider" },
        });
      } else {
        await expect(result).rejects.toThrow(Error);
      }
    } finally {
      await env.close();
    }
  });
}

test("cancel interrupts an active board stream", async () => {
  let requests = 0;
  const started = Promise.withResolvers<void>();
  let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
  const env = await localRuntime(() => {
    ++requests;
    return new Response(
      new ReadableStream({
        start(controller) {
          streamController = controller;
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"Partial board"},"finish_reason":null}]}\n\n',
            ),
          );
          started.resolve();
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  });
  const deltas: (string | undefined)[] = [];
  try {
    const result = env.runtime.dispatch(
      IpcMethod.GENERATE,
      {
        session_id: "active-board",
        board_recognition: true,
        messages: [
          {
            role: "user",
            content: [
              { type: "text", text: "Read board" },
              { type: "image_url", image_url: { url: "data:image/png;base64,AA==" } },
            ],
          },
        ],
      },
      (name, data) => {
        if (name === RuntimeEvent.LLM_DELTA) deltas.push(data.text);
      },
    );
    const outcome = result.then(
      () => undefined,
      (error: unknown) => error,
    );
    await started.promise;
    await env.runtime.dispatch(IpcMethod.CANCEL, { session_id: "active-board" }, () => {});
    expect(await outcome).toMatchObject({ name: "AbortError" });
    expect(requests).toBe(1);
    expect(deltas).toEqual([]);
  } finally {
    try {
      streamController?.close();
    } catch {
      /* The request can already be cancelled. */
    }
    await env.close();
  }
}, 15000);

test("messages interrupt a stream within one run", async () => {
  const started = Promise.withResolvers<void>();
  const disconnected = Promise.withResolvers<void>();
  const requests: ModelRequest[] = [];
  const fixture = await localRuntime((body) => {
    requests.push(body);
    if (requests.length > 1) return sse(modelText("Finished"));
    return new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","reasoning_content":"Thinking"},"finish_reason":null}]}\n\n',
            ),
          );
          started.resolve();
        },
        cancel() {
          disconnected.resolve();
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  });
  try {
    const { runtime } = fixture;
    await runtime.dispatch(IpcMethod.CREATE_SESSION, { id: "live" }, () => {});
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: Session creation above installs the live conversation.
    const conversation = runtime["sessions"].get("live")!;
    const join = spyOn(conversation.session, "joinActiveTurn");
    const abort = spyOn(conversation.session, "abort");
    expect(
      await runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "live", message: "before run" },
        () => {},
      ),
    ).toHaveProperty("accepted", false);
    const events: string[] = [];
    const run = runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "live", instruction: "Start" },
      (name) => events.push(name),
    );
    await started.promise;
    await expect(
      runtime.dispatch(IpcMethod.RUN, { session_id: "live", instruction: "Duplicate" }, () => {}),
    ).rejects.toThrow(Error);
    const first = runtime.dispatch(
      IpcMethod.MESSAGE,
      { session_id: "live", message: "/literal\nfirst" },
      () => {},
    );
    const second = runtime.dispatch(
      IpcMethod.MESSAGE,
      { session_id: "live", message: "second" },
      () => {},
    );
    expect(await first).toEqual({ accepted: true });
    expect(await second).toEqual({ accepted: true });
    expect(await run).toHaveProperty("final_message", "Finished");
    await disconnected.promise;
    // biome-ignore lint/style/noNonNullAssertion: The completed run and delivered messages require a model request.
    expect(userTexts(requests.at(-1)!).map(taskWithoutReminder)).toEqual([
      "Start",
      nativeSteeringText("/literal\nfirst"),
      nativeSteeringText("second"),
    ]);
    expect(join.mock.calls).toEqual([
      ["/literal\nfirst", undefined, { queue: "steering" }],
      ["second", undefined, { queue: "steering" }],
    ]);
    expect(await Promise.all(join.mock.results.map((result) => result.value))).toEqual([
      true,
      true,
    ]);
    expect(abort).toHaveBeenCalledTimes(1);
    expect(
      conversation.session.messages.filter((message) => message.role === "user"),
    ).toMatchObject([
      { role: "user", content: [{ type: "text", text: "Start" }], attribution: "user" },
      {
        role: "user",
        content: [{ type: "text", text: "/literal\nfirst" }],
        attribution: "user",
        steering: true,
      },
      {
        role: "user",
        content: [{ type: "text", text: "second" }],
        attribution: "user",
        steering: true,
      },
    ]);
    expect(conversation.run).toBeUndefined();
    expect(conversation.session.agent.hasQueuedMessages()).toBe(false);
    expect(events.filter((name) => name === RuntimeEvent.RUN_READY)).toHaveLength(1);
    expect(events.filter((name) => name === RuntimeEvent.MESSAGE)).toHaveLength(1);
    expect(
      await runtime.dispatch(IpcMethod.MESSAGE, { session_id: "live", message: "late" }, () => {}),
    ).toHaveProperty("accepted", false);
  } finally {
    await fixture.close();
  }
});

test("cancel rejects messages without continuation", async () => {
  const started = Promise.withResolvers<void>();
  let calls = 0;
  const fixture = await localRuntime(() => {
    ++calls;
    return new Response(
      new ReadableStream({
        start(controller) {
          const partial = {
            id: "proof",
            usage: reportedUsage,
            choices: [
              { index: 0, delta: { role: "assistant", content: "Working" }, finish_reason: null },
            ],
          };
          controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(partial)}\n\n`));
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  });
  try {
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      { id: "cancel", class_id: "cancel-class" },
      () => {},
    );
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "cancel", instruction: "Start" },
      (name) => {
        if (name === RuntimeEvent.DELTA) started.resolve();
      },
    );
    const outcome = run.then(
      () => undefined,
      (error: unknown) => error,
    );
    await started.promise;
    const cancel = fixture.runtime.dispatch(IpcMethod.CANCEL, { session_id: "cancel" }, () => {});
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "cancel", message: "Continue" },
        () => {},
      ),
    ).toHaveProperty("accepted", false);
    await cancel;
    expect(await outcome).toBeInstanceOf(Error);
    expect(calls).toBe(1);
    await fixture.runtime.dispatch(IpcMethod.CLOSE_SESSION, { session_id: "cancel" }, () => {});
    await fixture.runtime.dispatch(IpcMethod.CLOSE_SESSION, { session_id: "cancel" }, () => {});
  } finally {
    await fixture.close();
  }
});

test("writer messages preserve acceptance for unchanged files", async () => {
  const reviewerStarted = Promise.withResolvers<void>();
  const waitStarted = Promise.withResolvers<void>();
  const correctionStarted = Promise.withResolvers<void>();
  const reviewerRelease = Promise.withResolvers<void>();
  let writerCalls = 0;
  let reviewCalls = 0;
  const requests: ModelRequest[] = [];
  const fixture = await localRuntime(async (body) => {
    requests.push(body);
    if (JSON.stringify(body.messages).includes("REVIEW_PROOF")) {
      if (++reviewCalls === 1) {
        reviewerStarted.resolve();
        await reviewerRelease.promise;
      }
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "INTERRUPTED_REPORT",
            confidence: 1,
            findings: [],
          }),
        ),
      );
    }
    ++writerCalls;
    if (writerCalls === 1) return sse(modelTool("request_review", {}, "review-1"));
    if (writerCalls === 2) return sse(modelTool("wait_subagent", {}, "interrupt-wait"));
    if (writerCalls === 3) correctionStarted.resolve();
    return sse(modelText(writerCalls === 3 ? "Correction applied" : "Final answer"));
  });
  try {
    const files = await mappedNotes(fixture.root);
    const events: { name: RuntimeEvent; data: RuntimeEventData }[] = [];
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "writer",
        files,
        meta: {
          review: {
            system: "REVIEW_PROOF",
            prompt: "Review independently",
            maxRounds: 3,
            ...reviewScope,
          },
        },
      },
      () => {},
    );
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "writer", instruction: "Review notes" },
      (name, data) => {
        events.push({ name, data });
        if (name === RuntimeEvent.TOOL_CALL && data.name === "wait_subagent") waitStarted.resolve();
      },
    );
    await Promise.all([reviewerStarted.promise, waitStarted.promise]);
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "writer", message: "Keep the current notes" },
        () => {},
      ),
    ).toEqual({ accepted: true });
    await correctionStarted.promise;
    expect(reviewCalls).toBe(1);
    reviewerRelease.resolve();
    const result = await run;
    expect(result).toHaveProperty("final_message", "Final answer");
    expect(result).toHaveProperty("review_passed", true);
    expect(reviewCalls).toBe(1);
    const finished = events.filter(
      ({ name, data }) => name === RuntimeEvent.SUBAGENT && data.finished === true,
    );
    expect(finished.map(({ data }) => data)).toMatchObject([
      {
        session_id: "writer",
        child_id: "writer-review",
        role: "note_review",
        round: 1,
        stale: false,
      },
    ]);
    const sourceIds = finished[0].data.block_ids as string[];
    expect(sourceIds.length).toBeGreaterThan(0);
    for (const id of sourceIds) {
      expect(
        events.some(({ name, data }) => {
          const block = data.block;
          return (
            name === RuntimeEvent.SUBAGENT &&
            data.event === RuntimeEvent.EXECUTION &&
            block?.id === id &&
            block.kind === "text"
          );
        }),
      ).toBe(true);
    }
    const deliveryPrompts = requests.flatMap((request) =>
      request.messages.filter((message) =>
        JSON.stringify(message.content).includes("INTERRUPTED_REPORT"),
      ),
    );
    expect(deliveryPrompts).toMatchObject([{ role: "user" }]);
    expect(writerCalls).toBe(4);
    expect(automaticResults(fixture.runtime, "writer")).toMatchObject([
      {
        id: "review",
        kind: "review",
        run: 1,
        status: "completed",
        output: { correct: true },
        passed: true,
        stale: false,
      },
    ]);
    // biome-ignore lint/complexity/useLiteralKeys: The SDK must not record the report as user input.
    // biome-ignore lint/style/noNonNullAssertion: The completed writer run requires the created writer session.
    const native = fixture.runtime["sessions"].get("writer")!.session.messages;
    expect(
      native
        .filter((message) => message.role === "user")
        .some((message) => JSON.stringify(message.content).includes("INTERRUPTED_REPORT")),
    ).toBe(false);
  } finally {
    reviewerRelease.resolve();
    await fixture.close();
  }
});

test("a new prompt waits for an interrupted write to finish", async () => {
  const writing = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  let calls = 0;
  let safe = false;
  let published = false;
  const fixture = await localRuntime(() => {
    ++calls;
    if (calls === 1)
      return sse(modelTool("write", { path: "note.md", content: "Changed" }, "write-proof"));
    expect(safe).toBe(true);
    expect(published).toBe(true);
    return sse(modelText("Saved safely"));
  });
  try {
    const source = path.join(fixture.root, "note.md");
    await Bun.write(source, "Original");
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      { id: "write", tools: [WorkspaceTool.WRITE], files: { "note.md": source } },
      () => {},
    );
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: Session creation above installs the write conversation.
    const conversation = fixture.runtime["sessions"].get("write")!;
    const tool = conversation.session.agent.state.tools.find(
      (candidate) => candidate.name === "write",
    );
    if (!tool) throw new Error("Missing write tool");
    const execute = tool.execute.bind(tool);
    tool.execute = async (...args) => {
      const result = await execute(...args);
      writing.resolve();
      await release.promise;
      safe = true;
      return result;
    };
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "write", instruction: "Write the note" },
      (name) => {
        if (name === RuntimeEvent.FILE) published = true;
      },
    );
    await writing.promise;
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "write", message: "Continue after saving" },
        () => {},
      ),
    ).toEqual({ accepted: true });
    expect(calls).toBe(1);
    release.resolve();
    expect(await run).toHaveProperty("final_message", "Saved safely");
    expect(calls).toBe(2);
  } finally {
    release.resolve();
    await fixture.close();
  }
});

test("completion accepts and runs a boundary message or rejects it", async () => {
  let calls = 0;
  const fixture = await localRuntime(() => sse(modelText(`Answer ${++calls}`)));
  try {
    await fixture.runtime.dispatch(IpcMethod.CREATE_SESSION, { id: "boundary" }, () => {});
    // biome-ignore lint/complexity/useLiteralKeys: Bracket access permits this white-box check of private runtime state.
    // biome-ignore lint/style/noNonNullAssertion: Session creation above installs the boundary conversation.
    const conversation = fixture.runtime["sessions"].get("boundary")!;
    const workspace = conversation.workspace;
    const join = spyOn(conversation.session, "joinActiveTurn");
    const changes = workspace.changes.bind(workspace);
    let injected = false;
    workspace.changes = async () => {
      const result = await changes();
      if (!injected) {
        injected = true;
        expect(
          await fixture.runtime.dispatch(
            IpcMethod.MESSAGE,
            { session_id: "boundary", message: "At completion" },
            () => {},
          ),
        ).toEqual({ accepted: true });
      }
      return result;
    };
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: "boundary", instruction: "Start" },
        () => {},
      ),
    ).toHaveProperty("final_message", "Answer 2");
    expect(calls).toBe(2);
    expect(join).toHaveBeenCalledWith("At completion", undefined, { queue: "steering" });
    expect(await join.mock.results[0].value).toBe(false);
    const users = conversation.session.messages.filter((message) => message.role === "user");
    expect(users).toMatchObject([
      { role: "user", content: [{ type: "text", text: "Start" }], attribution: "user" },
      { role: "user", content: [{ type: "text", text: "At completion" }], attribution: "user" },
    ]);
    expect(users[1]).not.toHaveProperty("steering");
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: "boundary", message: "After completion" },
        () => {},
      ),
    ).toHaveProperty("accepted", false);
  } finally {
    await fixture.close();
  }
});

test("reviewer retains history and refreshes notes across rounds", async () => {
  const original = "D_X";
  const corrected = "D_2X";
  const feedback = "REVISION_2X";
  const firstReport = JSON.stringify({
    correct: false,
    explanation: "REPORT_FIRST",
    confidence: 1,
    findings: [],
  });
  const finalReport = JSON.stringify({
    correct: true,
    explanation: "The saved derivative is correct.",
    confidence: 1,
    findings: [],
  });
  const reviewerRequests: ModelRequest[] = [];
  let writers = 0;
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("REVIEW_CONTINUITY")) {
      reviewerRequests.push(body);
      const call = reviewerRequests.length;
      if (call === 1 || call === 3)
        return sse(modelTool("read", { path: "note_knowledge.md" }, `read-round-${call}`));
      return sse(modelText(call === 2 ? firstReport : finalReport));
    }
    ++writers;
    if (writers === 1) return sse(modelTool("request_review", {}, "review-first"));
    if (writers === 2 || writers === 5)
      return sse(modelTool("wait_subagent", {}, `report-${writers}`));
    if (writers === 3)
      return sse(
        modelTool("write", { path: "note_knowledge.md", content: corrected }, "correct-note"),
      );
    if (writers === 4)
      return sse(modelTool("request_review", { message: feedback }, "review-again"));
    return sse(modelText("Reviewed correction"));
  });
  try {
    const files: Record<string, string> = {};
    for (const name of [
      "lecture_source.md",
      "note_knowledge.md",
      "note_gossip.md",
      "note_notice.md",
    ]) {
      files[name] = path.join(fixture.root, name);
      await Bun.write(files[name], name === "note_knowledge.md" ? original : "Notes");
    }
    const events: RuntimeEventData[] = [];
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "continuity",
        tools: [WorkspaceTool.WRITE],
        files,
        meta: {
          review: {
            system: "REVIEW_CONTINUITY",
            prompt: "Review the saved notes",
            maxRounds: 2,
            ...reviewScope,
          },
        },
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "continuity", instruction: "Review and correct the notes" },
      (name, data) => {
        if (name === RuntimeEvent.SUBAGENT) events.push(data);
      },
    );
    expect(result).toMatchObject({
      final_message: "Reviewed correction",
      review_passed: true,
    });
    expect(writers).toBe(6);
    expect(reviewerRequests).toHaveLength(4);
    const secondRound = reviewerRequests[2];
    const priorReports = secondRound.messages.filter(
      (message) =>
        message.role === "assistant" && JSON.stringify(message.content).includes("REPORT_FIRST"),
    );
    expect(priorReports).toHaveLength(1);
    expect(userTexts(secondRound).at(-1)).toContain(feedback);
    const readResult = (request: ModelRequest) =>
      JSON.stringify(request.messages.filter((message) => message.role === "tool").at(-1)?.content);
    expect(readResult(reviewerRequests[1])).toContain(original);
    expect(readResult(reviewerRequests[3])).toContain(corrected);
    expect(readResult(reviewerRequests[3])).not.toContain(original);
    const ready = events.filter((event) => event.event === RuntimeEvent.RUN_READY);
    expect(ready.map((event) => event.child_id)).toEqual([
      "continuity-review",
      "continuity-review",
    ]);
    const finished = events.filter((event) => event.finished === true);
    expect(finished.map((event) => event.stale)).toEqual([false, false]);
    await fixture.runtime.dispatch(IpcMethod.CLOSE_SESSION, { session_id: "continuity" }, () => {});
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: "continuity-review", instruction: "Review after close" },
        () => {},
      ),
    ).rejects.toThrow(Error);
  } finally {
    await fixture.close();
  }
});

test("reviewer messages change only the reviewer turn", async () => {
  const reviewerStarted = Promise.withResolvers<void>();
  let reviewers = 0;
  let writers = 0;
  let child = "";
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("REVIEW_TARGET")) {
      if (++reviewers === 1)
        return new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(
                new TextEncoder().encode(
                  'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"Reviewing"},"finish_reason":null}]}\n\n',
                ),
              );
              reviewerStarted.resolve();
            },
          }),
          { headers: { "Content-Type": "text/event-stream" } },
        );
      expect(userTexts(body).at(-1)).toBe(nativeSteeringText("Stop reviewing and finish now"));
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "Checked",
            confidence: 1,
            findings: [],
          }),
        ),
      );
    }
    ++writers;
    if (writers === 1) return sse(modelTool("request_review", {}, "review-target"));
    if (writers === 2) return sse(modelTool("wait_subagent", {}, "target-result"));
    return sse(modelText("Reviewed"));
  });
  try {
    const files = await mappedNotes(fixture.root);
    const events: RuntimeEventData[] = [];
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "parent",
        files,
        meta: {
          review: {
            system: "REVIEW_TARGET",
            prompt: "Review",
            maxRounds: 1,
            ...reviewScope,
          },
        },
      },
      () => {},
    );
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "parent", instruction: "Review notes" },
      (name, data) => {
        if (name === RuntimeEvent.SUBAGENT) {
          events.push(data);
          if (data.event === RuntimeEvent.RUN_READY) child = String(data.child_id);
        }
      },
    );
    await reviewerStarted.promise;
    expect(child).not.toBe("");
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: child, message: "Stop reviewing and finish now" },
        () => {},
      ),
    ).toEqual({ accepted: true });
    expect(await run).toHaveProperty("final_message", "Reviewed");
    expect(writers).toBe(3);
    expect(reviewers).toBe(2);
    expect(events.find((event) => event.finished === true)).toHaveProperty("stale", false);
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: child, message: "After completion" },
        () => {},
      ),
    ).toHaveProperty("accepted", false);
  } finally {
    await fixture.close();
  }
});

test("explicit stop cancels parent and reviewer without delivery", async () => {
  const reviewerStarted = Promise.withResolvers<void>();
  let reviewerId = "";
  const lifecycle: RuntimeEventData[] = [];
  const fixture = await localRuntime((body) => {
    if (!JSON.stringify(body.messages).includes("REVIEW_STOP")) {
      return sse(
        body.messages.some((message) => message.role === "tool")
          ? modelTool("wait_subagent", {}, "stop-wait")
          : modelTool("request_review", {}, "review-stop"),
      );
    }
    return new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"id":"proof","choices":[{"index":0,"delta":{"role":"assistant","content":"Reviewing"},"finish_reason":null}]}\n\n',
            ),
          );
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  });
  try {
    const files = await mappedNotes(fixture.root);
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "stop-parent",
        files,
        meta: {
          review: {
            system: "REVIEW_STOP",
            prompt: "Review",
            maxRounds: 1,
            ...reviewScope,
          },
        },
      },
      () => {},
    );
    const run = fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "stop-parent", instruction: "Review notes" },
      (name, data) => {
        if (name === RuntimeEvent.SUBAGENT) {
          reviewerId = String(data.child_id);
          if (typeof data.finished === "boolean") lifecycle.push(data);
          if (data.event === RuntimeEvent.DELTA) reviewerStarted.resolve();
        }
      },
    );
    const outcome = run.then(
      () => undefined,
      (error: unknown) => error,
    );
    await reviewerStarted.promise;
    await fixture.runtime.dispatch(IpcMethod.CANCEL, { session_id: "stop-parent" }, () => {});
    expect(await outcome).toBeInstanceOf(Error);
    expect(lifecycle.map((event) => event.finished)).toEqual([false, true]);
    expect(lifecycle.at(-1)).not.toHaveProperty("content");
    expect(
      await fixture.runtime.dispatch(
        IpcMethod.MESSAGE,
        { session_id: reviewerId, message: "Late" },
        () => {},
      ),
    ).toHaveProperty("accepted", false);
    await fixture.runtime.dispatch(
      IpcMethod.CLOSE_SESSION,
      { session_id: "stop-parent" },
      () => {},
    );
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: reviewerId, instruction: "Late" },
        () => {},
      ),
    ).rejects.toThrow(Error);
  } finally {
    await fixture.close();
  }
});

test("reviewer corrects malformed reports in the same round", async () => {
  let reviewerCalls = 0;
  const fixture = await localRuntime((body) => {
    if (JSON.stringify(body.messages).includes("REVIEW_INVALID")) {
      ++reviewerCalls;
      if (reviewerCalls === 1) return sse(modelText("not valid JSON"));
      expect(JSON.stringify(body.messages)).toContain("not valid JSON");
      if (reviewerCalls === 2) return sse(modelText('{"correct":"yes"}'));
      expect(JSON.stringify(body.messages)).toContain('{\\"correct\\":\\"yes\\"}');
      return sse(
        modelText(
          JSON.stringify({
            correct: true,
            explanation: "Checked",
            confidence: 1,
            findings: [],
          }),
        ),
      );
    }
    const count = body.messages.filter((message) => message.role === "tool").length;
    if (!count) return sse(modelTool("request_review", {}, "invalid-review"));
    if (count === 1) return sse(modelTool("wait_subagent", {}, "invalid-result"));
    return sse(modelText("Complete"));
  });
  try {
    const files = await mappedNotes(fixture.root);
    const events: RuntimeEventData[] = [];
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "invalid",
        files,
        meta: {
          review: {
            system: "REVIEW_INVALID",
            prompt: "Review",
            maxRounds: 1,
            ...reviewScope,
          },
        },
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "invalid", instruction: "Review" },
      (name, data) => {
        if (name === RuntimeEvent.SUBAGENT) events.push(data);
      },
    );
    expect(result).toHaveProperty("final_message", "Complete");
    expect(result).toHaveProperty("review_passed", true);
    expect(events.filter((event) => event.finished === false)).toHaveLength(1);
    expect(events.filter((event) => event.finished === true)).toHaveLength(1);
    // biome-ignore lint/style/noNonNullAssertion: The lifecycle assertions above require the reviewer start event.
    const child = events.find((event) => event.finished === false)!.child_id!;
    await fixture.runtime.dispatch(IpcMethod.CLOSE_SESSION, { session_id: "invalid" }, () => {});
    await expect(
      fixture.runtime.dispatch(IpcMethod.RUN, { session_id: child, instruction: "Late" }, () => {}),
    ).rejects.toThrow(Error);
    expect(reviewerCalls).toBe(3);
  } finally {
    await fixture.close();
  }
});

async function catalogFixture() {
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch(request) {
      const { pathname } = new URL(request.url);
      if (!pathname.endsWith("/models")) return new Response("not found", { status: 404 });
      if (pathname.startsWith("/v2/")) return Response.json({ data: [] });
      return Response.json({
        data: [
          {
            id: "proof",
            limit: { context: 200_000, output: 8_000 },
            modalities: { input: ["text", "image/png"] },
            capabilities: { reasoning: { supported: true } },
          },
          { id: "plain", limit: { context: 64_000, output: 4_000 } },
        ],
      });
    },
  });
  const directory = await mkdtemp(path.join(tmpdir(), "runtime-catalog-"));
  const runtime = new Runtime(
    path.join(directory, "runtime"),
    undefined,
    undefined,
    registeredRoles,
  );
  const base = `http://127.0.0.1:${server.port}`;
  await runtime.dispatch(
    IpcMethod.CONFIGURE,
    {
      models: JSON.stringify({
        providers: {
          local: {
            api: "openai-completions",
            auth: "none",
            baseUrl: `${base}/v1`,
            models: [
              {
                id: "proof",
                input: ["text", "image"],
                contextWindow: 8_000,
                maxTokens: 1_000,
                compat: { supportsDeveloperRole: false },
              },
            ],
          },
          second: {
            api: "openai-completions",
            auth: "none",
            baseUrl: `${base}/v1`,
            models: [
              { id: "plain", input: ["text", "image"], contextWindow: 4_000, maxTokens: 500 },
            ],
          },
        },
      }),
      roles: Bun.YAML.stringify({
        ...fixedRoles("local/proof:off"),
        note_writer: "second/plain:high",
      }),
    },
    () => {},
  );
  return {
    runtime,
    base,
    async close() {
      await runtime.close();
      server.stop(true);
      await rm(directory, { recursive: true, force: true });
    },
  };
}

test("catalog reports structured providers, models and selectors", async () => {
  const fixture = await catalogFixture();
  try {
    const catalog = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, () => {});
    expect(catalog.providers.map((provider) => provider.id)).toEqual(["local", "second"]);
    expect(catalog.providers[0].models).toEqual([
      {
        id: "proof",
        contextWindow: 8_000,
        maxTokens: 1_000,
        input: ["text", "image"],
        compat: { supportsDeveloperRole: false },
      },
    ]);
    expect(catalog.selectors.default).toBe("local/proof:off");
    expect(catalog.selectors.note_writer).toBe("second/plain:high");
    expect(catalog.roles.default).toEqual({
      provider: "local",
      model: "proof",
      thinkingLevel: "off",
    });
  } finally {
    await fixture.close();
  }
});

test("models_set replaces complete model definitions", async () => {
  const fixture = await catalogFixture();
  try {
    const catalog = await fixture.runtime.dispatch(
      IpcMethod.MODELS_SET,
      {
        provider: "local",
        models: [
          {
            id: "proof",
            contextWindow: 200_000,
            maxTokens: 8_000,
            input: ["text", "image"],
            reasoning: true,
          },
        ],
      },
      () => {},
    );
    expect(catalog.providers[0].models).toEqual([
      {
        id: "proof",
        contextWindow: 200_000,
        maxTokens: 8_000,
        input: ["text", "image"],
        reasoning: true,
      },
    ]);
    expect(catalog.definitions.models.providers.local.models[0]).toEqual(
      catalog.providers[0].models[0],
    );
    expect(catalog.definitions.models.providers.local.models[0].compat).toBeUndefined();
  } finally {
    await fixture.close();
  }
});

test("discover reads the endpoint model list", async () => {
  const fixture = await catalogFixture();
  try {
    const result = await fixture.runtime.dispatch(
      IpcMethod.DISCOVER,
      { provider: "local" },
      () => {},
    );
    expect(result.base_url).toBe(`${fixture.base}/v1`);
    expect(result.models).toEqual([
      {
        id: "plain",
        contextWindow: 64_000,
        maxTokens: 4_000,
        input: ["text"],
        reasoning: false,
      },
      {
        id: "proof",
        contextWindow: 200_000,
        maxTokens: 8_000,
        input: ["text", "image"],
        reasoning: true,
      },
    ]);
  } finally {
    await fixture.close();
  }
});

test("provider edits and removal preserve selectors", async () => {
  const fixture = await catalogFixture();
  try {
    const added = await fixture.runtime.dispatch(
      IpcMethod.PROVIDER_SET,
      {
        id: "third",
        base_url: `${fixture.base}/v1/`,
        api: "openai-completions",
        auth: "none",
      },
      () => {},
    );
    const third = added.providers.find((provider) => provider.id === "third");
    if (!third) throw new Error("Missing third provider");
    expect(third.models.map((model) => model.id)).toEqual(["plain", "proof"]);
    expect(third.baseUrl).toBe(`${fixture.base}/v1`);

    await expect(
      fixture.runtime.dispatch(
        IpcMethod.PROVIDER_SET,
        { id: "empty", base_url: `${fixture.base}/v2`, api: "openai-completions", auth: "none" },
        () => {},
      ),
    ).rejects.toThrow(Error);

    await expect(
      fixture.runtime.dispatch(IpcMethod.PROVIDER_REMOVE, { provider: "local" }, () => {}),
    ).rejects.toThrow(Error);

    const removed = await fixture.runtime.dispatch(
      IpcMethod.PROVIDER_REMOVE,
      { provider: "second" },
      () => {},
    );
    expect(removed.providers.map((provider) => provider.id)).toEqual(["local", "third"]);
    expect(removed.selectors.note_writer).toBe("second/plain:high");
    expect(removed.role_errors.note_writer.selector).toBe("second/plain:high");
  } finally {
    await fixture.close();
  }
});

test("adding a different provider does not rebind saved selectors", async () => {
  const fixture = await catalogFixture();
  try {
    await fixture.runtime.dispatch(IpcMethod.PROVIDER_REMOVE, { provider: "second" }, () => {});
    await fixture.runtime.dispatch(IpcMethod.PROVIDER_REMOVE, { provider: "local" }, () => {});
    const added = await fixture.runtime.dispatch(
      IpcMethod.PROVIDER_SET,
      {
        id: "third",
        base_url: `${fixture.base}/v1`,
        api: "openai-completions",
        auth: "none",
      },
      () => {},
    );
    expect(added.providers.map((provider) => provider.id)).toEqual(["third"]);
    expect(added.selectors.default).toBe("local/proof:off");
    expect(added.selectors.note_writer).toBe("second/plain:high");
    expect(added.roles).toEqual({});
    expect(added.role_errors.default).toMatchObject({ selector: "local/proof:off" });
    // An unresolvable selector passed explicitly still fails.
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.ROLE_SET,
        { role: "note_writer", selector: "third/missing" },
        () => {},
      ),
    ).rejects.toThrow();
    const assigned = await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      { role: AgentRole.DEFAULT, selector: "third/plain" },
      () => {},
    );
    expect(assigned.roles.default).toMatchObject({ provider: "third", model: "plain" });
    expect(assigned.role_errors.note_writer.selector).toBe("second/plain:high");
  } finally {
    await fixture.close();
  }
});

test("role defaults follow aliases until explicitly overridden", async () => {
  const fixture = await persistenceFixture();
  const edit = (role: string, selector: string) =>
    fixture.runtime.dispatch(IpcMethod.ROLE_SET, { role, selector }, fixture.emit);
  try {
    const initial = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    await fixture.runtime.dispatch(
      IpcMethod.CONFIGURE,
      {
        models: initial.definitions.models,
        roles: { default: "local/proof:off", note_writer: "local/proof:high" },
      },
      fixture.emit,
    );
    const configured = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, fixture.emit);
    expect(configured.selectors.note_assistant).toBe("@note_writer");
    expect(configured.roles.note_writer.thinkingLevel).toBe(Effort.High);
    expect(configured.roles.note_assistant).toEqual(configured.roles.note_writer);
    await edit("note_assistant", "@default");
    const independent = await edit("note_writer", "local/proof:low");
    expect(independent.selectors.note_assistant).toBe("@default");
    expect(independent.roles.note_assistant).toEqual(independent.roles.default);
    expect(independent.roles.note_assistant).not.toEqual(independent.roles.note_writer);
    const linked = await edit("note_assistant", "@note_writer");
    expect(linked.roles.note_assistant).toEqual(linked.roles.note_writer);
    await expect(edit("note_writer", "@note_assistant")).rejects.toThrow(Error);
    const updated = await edit("note_writer", "local/proof:high");
    expect(updated.roles.note_assistant.thinkingLevel).toBe(Effort.High);
  } finally {
    await fixture.close();
  }
});

test("role_set rewrites one selector and keeps the rest", async () => {
  const fixture = await catalogFixture();
  try {
    const catalog = await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      { role: "note_writer", selector: "local/proof:high" },
      () => {},
    );
    expect(catalog.selectors.note_writer).toBe("local/proof:high");
    expect(catalog.selectors.default).toBe("local/proof:off");
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.ROLE_SET,
        { role: "note_writer", selector: "local/missing:high" },
        () => {},
      ),
    ).rejects.toThrow();
    expect(
      (await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, () => {})).selectors.note_writer,
    ).toBe("local/proof:high");
  } finally {
    await fixture.close();
  }
});

test("a text-only provider stays usable across role registration and restart", async () => {
  const fixture = await persistenceFixture();
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch(request) {
      const pathname = new URL(request.url).pathname;
      if (pathname.endsWith("/models")) return Response.json({ data: [{ id: "proof" }] });
      if (pathname.endsWith("/chat/completions")) return sse(modelText("Text works"));
      return new Response("not found", { status: 404 });
    },
  });
  const board = "board_recognition";
  const generateParams: GenerateInput = { messages: [{ role: "user", content: "Read" }] };
  const extraRole: RoleDefinition = { id: "image_check", title: "Image check", input: ["image"] };
  let restored: Runtime | undefined;
  try {
    await fixture.runtime.dispatch(IpcMethod.PROVIDER_REMOVE, { provider: "local" }, fixture.emit);
    const staged = await fixture.runtime.dispatch(
      IpcMethod.PROVIDER_SET,
      {
        id: "local",
        base_url: `http://127.0.0.1:${server.port}/v1`,
        api: "openai-completions",
        auth: "none",
      },
      fixture.emit,
    );
    expect(staged.roles.default.model).toBe("proof");
    expect(staged.roles[board]).toBeUndefined();
    expect(staged.role_errors[board].selector).toBe("@default");
    await expect(
      fixture.runtime.dispatch(IpcMethod.CONFIGURE, staged.definitions, fixture.emit),
    ).rejects.toThrow(Error);
    const synced = await fixture.runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      {
        roles: [...registeredRoles, extraRole],
        selectors: { ...staged.selectors, compaction: "local/retired" },
      },
      fixture.emit,
    );
    expect(synced.role_errors.image_check).toEqual(staged.role_errors[board]);
    const edited = await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      { role: "note_writer", selector: "local/proof" },
      fixture.emit,
    );
    expect(edited.roles.note_writer.model).toBe("proof");
    const provider = {
      id: "local",
      definition: { ...edited.definitions.models.providers.local, headers: { "X-Test": "staged" } },
    };
    await fixture.runtime.dispatch(IpcMethod.PROVIDER_SET, provider, fixture.emit);
    const settings = fixture.snapshots.at(-1)?.settings;
    if (!settings) throw new Error("Missing staged settings");
    await fixture.runtime.close();
    restored = new Runtime(fixture.root, { ...settings, save: () => {} }, undefined, [
      ...registeredRoles,
      extraRole,
    ]);
    const info = await restored.dispatch(IpcMethod.INFO, {}, fixture.emit);
    expect(info.roles).toEqual(edited.roles);
    expect(info.role_errors).toEqual(edited.role_errors);
    await expect(
      restored.dispatch(IpcMethod.GENERATE, { ...generateParams, role: board }, fixture.emit),
    ).rejects.toThrow(Error);
    const generated = await restored.dispatch(IpcMethod.GENERATE, generateParams, fixture.emit);
    expect(generated).toHaveProperty("content", "Text works");
    const opened = await restored.dispatch(IpcMethod.CREATE_SESSION, { id: "text" }, fixture.emit);
    expect(opened).toMatchObject({ model: "proof" });
    await expect(
      restored.dispatch(IpcMethod.COMPACT, { session_id: "text" }, fixture.emit),
    ).rejects.toThrow(Error);
    const withVision = await restored.dispatch(
      IpcMethod.MODELS_SET,
      {
        provider: "local",
        models: [...staged.providers[0].models, { id: "vision", input: ["text", "image"] }],
      },
      fixture.emit,
    );
    expect(withVision.selectors[board]).toBe("@default");
    expect(withVision.role_errors[board]).toEqual(staged.role_errors[board]);
    const bound = await restored.dispatch(
      IpcMethod.ROLE_SET,
      { role: board, selector: "local/vision" },
      fixture.emit,
    );
    expect(bound.roles[board]).toMatchObject({ provider: "local", model: "vision" });
    expect(bound.role_errors[board]).toBeUndefined();
    expect(bound.role_errors.image_check).toEqual(staged.role_errors[board]);
  } finally {
    await restored?.close();
    await fixture.close();
    server.stop(true);
  }
});

test("role edits reject invalid branches and protect runnable alias dependents", async () => {
  const fixture = await catalogFixture();
  const emit = () => {};
  const edit = (role: string, selector: string) =>
    fixture.runtime.dispatch(IpcMethod.ROLE_SET, { role, selector }, emit);
  try {
    await fixture.runtime.dispatch(
      IpcMethod.MODELS_SET,
      { provider: "second", models: [{ id: "plain", input: ["text"] }] },
      emit,
    );
    await edit("note_writer", "local/proof");
    await edit("note_chunk", "@note_writer");
    const before = await edit("board_recognition", "@note_chunk");
    await expect(edit("note_writer", "second/plain")).rejects.toThrow(Error);
    await expect(edit("note_writer", "local/proof, @note_chunk")).rejects.toThrow(Error);
    await expect(edit("note_writer", "local/proof, pi/missing:high")).rejects.toThrow(Error);
    await expect(edit("note_writer", "local/proof, ")).rejects.toThrow(Error);
    await expect(edit("note_writer", "local/proof, local/proof:oops")).rejects.toThrow(Error);
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.ROLES_SYNC,
        {
          roles: registeredRoles,
          selectors: { ...before.selectors, ask_instant: "local/proof, @missing" },
        },
        emit,
      ),
    ).rejects.toThrow(Error);
    const after = await fixture.runtime.dispatch(IpcMethod.CATALOG, {}, emit);
    expect(after.selectors).toEqual(before.selectors);
    expect(after.roles.board_recognition).toEqual(before.roles.board_recognition);
  } finally {
    await fixture.close();
  }
});

test("review extensions enforce tools and ordered hooks", async () => {
  let writers = 0;
  let reviewers = 0;
  const hooks: string[] = [];
  const report = JSON.stringify({
    correct: true,
    explanation: "Checked",
    confidence: 1,
    findings: [
      {
        title: "Optional",
        body: "Wording only",
        priority: 3,
        confidence: 1,
        file_path: "appendix.md",
        line_start: 1,
        line_end: 1,
      },
    ],
  });
  const fixture = await localRuntime(
    (body) => {
      const review = JSON.stringify(body.messages).includes("EXTENSION_REVIEW");
      if (!review) {
        expect(JSON.stringify(body)).not.toContain("audit_document");
        ++writers;
        if (writers === 1) return sse(modelTool("request_review", {}, "extension-review"));
        if (writers === 2) return sse(modelTool("wait_subagent", {}, "extension-result"));
        return sse(modelText("Done"));
      }
      ++reviewers;
      if (reviewers === 1) return sse(modelText(report));
      if (reviewers === 2) {
        return sse(modelTool("audit_document", { path: "appendix.md" }, "audit"));
      }
      expect(JSON.stringify(body)).toContain("AUDIT_OK");
      return sse(modelText(report));
    },
    async (request) => {
      if (request.kind === "tool") {
        expect(request.role).toBe("note_review");
        expect(request.name).toBe("audit_document");
        const workspace = request.arguments.workspace;
        expect(await Bun.file(workspace["appendix.md"]).text()).toBe("Appendix");
        return { content: [{ type: "text", text: "AUDIT_OK" }], details: {} };
      }
      hooks.push(request.name);
      if (request.name === "alpha/require-audit") {
        const calls = (request as CompletionCallbackRequest).arguments.tool_calls;
        return calls.some((call) => call.name === "audit_document")
          ? null
          : { continue: "Run audit_document before completion" };
      }
      return null;
    },
  );
  try {
    const files: Record<string, string> = {};
    for (const name of [...reviewScope.sources, ...reviewScope.targets, "appendix.md"]) {
      files[name] = path.join(fixture.root, name);
      await Bun.write(files[name], "Appendix");
    }
    await fixture.runtime.dispatch(
      IpcMethod.CREATE_SESSION,
      {
        id: "extension-parent",
        files,
        meta: {
          review: {
            system: "EXTENSION_REVIEW",
            prompt: "Review",
            maxRounds: 1,
            ...reviewScope,
            targets: [...reviewScope.targets, "appendix.md"],
          },
        },
        extensions: {
          reviewer: {
            prompts: ["Review extension criterion"],
            tools: [
              {
                name: "audit_document",
                description: "Audit a document.",
                parameters: {
                  type: "object",
                  properties: { path: { type: "string" } },
                  required: ["path"],
                  additionalProperties: false,
                },
              },
            ],
            completion_hooks: [
              { owner: "zeta", id: "last", priority: 10 },
              { owner: "alpha", id: "require-audit", priority: 0 },
              { owner: "alpha", id: "after", priority: 1 },
            ],
          },
        },
      },
      () => {},
    );
    const result = await fixture.runtime.dispatch(
      IpcMethod.RUN,
      { session_id: "extension-parent", instruction: "Write" },
      () => {},
    );
    expect(result).toHaveProperty("final_message", "Done");
    expect(reviewers).toBe(3);
    expect(hooks).toEqual([
      "alpha/require-audit",
      "alpha/after",
      "zeta/last",
      "alpha/require-audit",
      "alpha/after",
      "zeta/last",
    ]);
  } finally {
    await fixture.close();
  }
});

test("session rejects tools without a declaration", async () => {
  const fixture = await localRuntime(() => sse(modelText("Unused")));
  try {
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id: "undeclared",
          tools: ["unknown_tool"],
        },
        () => {},
      ),
    ).rejects.toThrow(Error);
  } finally {
    await fixture.close();
  }
});

for (const role of ["note_chunk", "ask_research", "note_writer"]) {
  test(`${role} completion hooks require a tool without review`, async () => {
    let turns = 0;
    const hooks: string[] = [];
    const fixture = await localRuntime(
      (body) => {
        ++turns;
        if (turns === 1) return sse(modelText("Premature answer"));
        if (turns === 2) {
          return sse(modelTool("output_check", {}, "output-check"));
        }
        expect(JSON.stringify(body)).toContain("OUTPUT_OK");
        return sse(modelText("Checked answer"));
      },
      async (request) => {
        expect(request.role).toBe(role);
        if (request.kind === "tool")
          return { content: [{ type: "text", text: "OUTPUT_OK" }], details: {} };
        expect(request.kind).toBe("completion_hook");
        hooks.push(request.name);
        const calls = (request as CompletionCallbackRequest).arguments.tool_calls;
        return request.name === "a/require-check" &&
          !calls.some((call) => call.name === "output_check")
          ? { continue: "Run output_check before completion" }
          : null;
      },
    );
    try {
      await fixture.runtime.dispatch(
        IpcMethod.CREATE_SESSION,
        {
          id: "role-parent",
          role,
          tools: [],
          extensions: {
            tools: [
              {
                name: "output_check",
                description: "Check the output.",
                parameters: { type: "object", properties: {}, additionalProperties: false },
              },
            ],
            completion_hooks: [
              { owner: "z", id: "after", priority: 0 },
              { owner: "a", id: "require-check", priority: 0 },
            ],
          },
        },
        () => {},
      );
      const result = await fixture.runtime.dispatch(
        IpcMethod.RUN,
        { session_id: "role-parent", instruction: "Answer" },
        () => {},
      );
      expect(result).toHaveProperty("final_message", "Checked answer");
      expect(turns).toBe(3);
      expect(hooks).toEqual(["a/require-check", "z/after", "a/require-check", "z/after"]);
    } finally {
      await fixture.close();
    }
  });
}

test("registered roles prune stale settings and preserve custom assignments", async () => {
  const fixture = await persistenceFixture();
  try {
    await fixture.runtime.dispatch(IpcMethod.PING, {}, fixture.emit);
    const roles: RoleDefinition[] = [{ id: "plugin.custom", title: "Custom", input: ["text"] }];
    const catalog = await fixture.runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      { roles, selectors: { default: "local/proof:off", retired: "@missing" } },
      fixture.emit,
    );
    expect(catalog).toHaveProperty("selectors", {
      default: "local/proof:off",
      compaction: "@default",
      "plugin.custom": "@default",
    });
    await fixture.runtime.dispatch(
      IpcMethod.ROLE_SET,
      { role: "plugin.custom", selector: "local/proof:high" },
      fixture.emit,
    );
    await fixture.runtime.dispatch(IpcMethod.ROLES_SYNC, { roles }, fixture.emit);
    // biome-ignore lint/style/noNonNullAssertion: Role synchronization persists settings before dispatch returns.
    const selected = fixture.snapshots.at(-1)!.settings!.roles;
    expect(selected["plugin.custom"]).toBe("local/proof:high");
    const result = await fixture.runtime.dispatch(
      IpcMethod.ROLES_SYNC,
      { roles: [] },
      fixture.emit,
    );
    expect(result).toHaveProperty("selectors", {
      default: "local/proof:off",
      compaction: "@default",
    });
    await expect(
      fixture.runtime.dispatch(
        IpcMethod.ROLE_SET,
        { role: "plugin.custom", selector: "@default" },
        fixture.emit,
      ),
    ).rejects.toThrow(Error);
  } finally {
    await fixture.close();
  }
});
