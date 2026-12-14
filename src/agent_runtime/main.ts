import { mkdir, readFile } from "node:fs/promises";
import path from "node:path";
import { createInterface } from "node:readline";
import type { CallbackRequest, CallbackResult } from "./extensions";
import type { IpcResults } from "./runtime";
import type {
  IpcRequest,
  PersistenceSnapshot,
  RuntimeBootstrap,
  RuntimeEvent,
  RuntimeEventData,
} from "./schemas";

const dataDirectory = process.argv[2];
if (!dataDirectory) throw new Error("The runtime data directory is required");
const root = path.resolve(dataDirectory);
await mkdir(root, { recursive: true, mode: 0o700 });
for (const key of Object.keys(process.env)) {
  if (key.startsWith("PI_") || key.startsWith("OMP_") || key.startsWith("OTEL_"))
    delete process.env[key];
}
// The SDK otherwise uses the launcher's trace as the parent of unrelated requests.
delete process.env.TRACEPARENT;
process.env.PI_CODING_AGENT_DIR = root;
// SDK imports read environment settings. Load them only after environment isolation.
const [
  { Runtime },
  { IpcResponseType, runtimeBootstrapSchema, validate },
  { configureTelemetry, shutdownTelemetry, withTaskContext },
] = await Promise.all([import("./runtime"), import("./schemas"), import("./telemetry")]);
const bootstrap: RuntimeBootstrap = validate(
  runtimeBootstrapSchema,
  JSON.parse(await readFile(path.join(root, "bootstrap.json"), "utf8")),
  "runtime bootstrap",
);
if (bootstrap.telemetry) await configureTelemetry(bootstrap.telemetry);
type RuntimeFrame =
  | ({ type: "callback"; id: string } & CallbackRequest)
  | ({ type: "persistence" } & PersistenceSnapshot)
  | { type: "event"; id: string; name: RuntimeEvent; data: RuntimeEventData }
  | { type: "result"; id: string; result: IpcResults[keyof IpcResults] }
  | { type: "error"; id?: string; error: string };
const send = (message: RuntimeFrame) => process.stdout.write(`${JSON.stringify(message)}\n`);
const callbacks = new Map<
  string,
  {
    resolve: (result: CallbackResult) => void;
    reject: (error: Error) => void;
  }
>();
let closed = false;
const callback = (request: CallbackRequest, signal?: AbortSignal): Promise<CallbackResult> => {
  if (closed) return Promise.reject(new Error("Agent callback transport is closed"));
  if (signal?.aborted)
    return Promise.reject(signal.reason ?? new Error("Agent callback cancelled"));
  const { promise, resolve, reject } = Promise.withResolvers<CallbackResult>();
  const id = crypto.randomUUID();
  const cleanup = () => {
    callbacks.delete(id);
    signal?.removeEventListener("abort", abort);
  };
  const abort = () => {
    cleanup();
    reject(signal?.reason ?? new Error("Agent callback cancelled"));
  };
  callbacks.set(id, {
    resolve: (result) => {
      cleanup();
      resolve(result);
    },
    reject: (error) => {
      cleanup();
      reject(error);
    },
  });
  signal?.addEventListener("abort", abort, { once: true });
  try {
    send({ type: "callback", id, ...request });
  } catch (error) {
    cleanup();
    reject(error);
  }
  return promise;
};
const runtime = new Runtime(
  root,
  {
    models: bootstrap.models ?? undefined,
    roles: bootstrap.roles ?? undefined,
    credentials: bootstrap.credentials,
    save: (snapshot) => {
      send({ type: IpcResponseType.PERSISTENCE, ...snapshot });
    },
  },
  callback,
  bootstrap.registered_roles,
);
const input = createInterface({ input: process.stdin });
const requests = new Set<Promise<void>>();
try {
  for await (const line of input) {
    let request: IpcRequest;
    try {
      const input = JSON.parse(line) as
        | IpcRequest
        | { callback_id: string; result: CallbackResult; error?: string };
      if ("callback_id" in input) {
        const pending = callbacks.get(input.callback_id);
        if (pending) {
          if (input.error !== undefined) pending.reject(new Error(input.error));
          else pending.resolve(input.result);
        }
        continue;
      }
      request = input;
    } catch {
      send({ type: IpcResponseType.ERROR, error: "Invalid IPC request" });
      continue;
    }
    const operation = (async () => {
      try {
        const result = await withTaskContext(request, () =>
          runtime.dispatch(request.method, request.params, (name, data) =>
            send({ id: request.id, type: IpcResponseType.EVENT, name, data }),
          ),
        );
        send({ id: request.id, type: IpcResponseType.RESULT, result });
      } catch (error) {
        send({
          id: request.id,
          type: IpcResponseType.ERROR,
          error: error instanceof Error ? error.message : String(error),
        });
      }
    })();
    requests.add(operation);
    operation.finally(() => requests.delete(operation));
  }
} finally {
  closed = true;
  for (const pending of callbacks.values()) {
    pending.reject(new Error("Agent callback transport is closed"));
  }
  try {
    await runtime.close();
  } finally {
    try {
      await Promise.allSettled(requests);
    } finally {
      await shutdownTelemetry();
    }
  }
}
