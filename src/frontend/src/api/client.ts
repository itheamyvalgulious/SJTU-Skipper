import type { JsonValue } from "./schemas";

export class ApiError extends Error {
  readonly status: number;
  readonly body: JsonValue;

  constructor(status: number, body: JsonValue) {
    const detail =
      typeof body === "object" && body !== null && "detail" in body ? body.detail : body;
    super(typeof detail === "string" ? detail : `请求失败（${status}）：${JSON.stringify(detail)}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

let requests = new AbortController();

export function cancelSessionRequests(): void {
  requests.abort();
  requests = new AbortController();
}

async function parseResponse<T>(path: string, response: Response, signal: AbortSignal): Promise<T> {
  const text = await response.text();
  signal.throwIfAborted();
  let payload: JsonValue = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = text;
    }
  }
  if (!response.ok) {
    if (
      response.status === 401 &&
      !path.startsWith("/api/auth/") &&
      !path.startsWith("/api/admin/")
    ) {
      window.dispatchEvent(new CustomEvent("auth:unauthorized"));
    }
    throw new ApiError(response.status, payload);
  }
  return payload as T;
}

export async function requestJson<T>(method: string, path: string, body?: object): Promise<T> {
  const { signal } = requests;
  const init: RequestInit = {
    method,
    signal,
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  };
  if (body !== undefined) {
    init.headers = { ...init.headers, "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  return parseResponse<T>(path, response, signal);
}

export async function uploadMultipart<T>(path: string, formData: FormData): Promise<T> {
  const { signal } = requests;
  const response = await fetch(path, {
    method: "POST",
    signal,
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    body: formData,
  });
  return parseResponse<T>(path, response, signal);
}
