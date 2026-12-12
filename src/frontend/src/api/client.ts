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

export async function requestJson<T>(method: string, path: string, body?: object): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  const text = await response.text();
  let payload: JsonValue = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = text;
    }
  }
  if (!response.ok) throw new ApiError(response.status, payload);
  return payload as T;
}
