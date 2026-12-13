import { ApiError, requestJson } from "./client";
import type { AuthSessionResponse, WsEvent } from "./schemas";

export type WsHandler = (event: WsEvent) => void;

export class WsClient {
  private static socket: WebSocket | null = null;
  private static retryMs = 500;
  private static reconnectTimer: number | null = null;
  private static readonly clients = new Set<WsClient>();
  private readonly handlers = new Set<WsHandler>();
  constructor(
    private readonly onConnectionChange?: (connected: boolean) => void,
    private readonly canReconnect?: (userId: string) => boolean,
  ) {}

  connect(): void {
    if (WsClient.clients.has(this)) return;
    WsClient.clients.add(this);
    if (WsClient.socket?.readyState === WebSocket.OPEN) this.onConnectionChange?.(true);
    else if (!WsClient.socket && WsClient.reconnectTimer === null) WsClient.open();
  }

  close(): void {
    if (!WsClient.clients.delete(this)) return;
    this.onConnectionChange?.(false);
    if (WsClient.clients.size) return;
    if (WsClient.reconnectTimer !== null) window.clearTimeout(WsClient.reconnectTimer);
    WsClient.reconnectTimer = null;
    const socket = WsClient.socket;
    WsClient.socket = null;
    socket?.close();
  }

  subscribe(handler: WsHandler): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  private static open(): void {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${location.host}/ws`);
    WsClient.socket = socket;
    socket.addEventListener("open", () => {
      if (WsClient.socket !== socket) return;
      WsClient.retryMs = 500;
      for (const client of WsClient.clients) client.onConnectionChange?.(true);
    });
    socket.addEventListener("message", (message) => {
      if (WsClient.socket !== socket) return;
      const value: WsEvent = JSON.parse(message.data);
      for (const client of WsClient.clients) for (const handler of client.handlers) handler(value);
    });
    socket.addEventListener("close", () => {
      if (WsClient.socket !== socket) return;
      WsClient.socket = null;
      for (const client of WsClient.clients) client.onConnectionChange?.(false);
      if (WsClient.clients.size) WsClient.scheduleReconnect();
    });
    socket.addEventListener("error", () => socket.close());
  }

  private static scheduleReconnect(): void {
    if (WsClient.reconnectTimer !== null) return;
    const delay = WsClient.retryMs;
    WsClient.retryMs = Math.min(WsClient.retryMs * 2, 30_000);
    const timer = window.setTimeout(async () => {
      let session: AuthSessionResponse;
      try {
        session = await requestJson<AuthSessionResponse>("GET", "/api/auth/me");
      } catch (error) {
        if (WsClient.reconnectTimer !== timer) return;
        WsClient.reconnectTimer = null;
        if (error instanceof ApiError && error.status === 401) return;
        WsClient.scheduleReconnect();
        return;
      }
      if (WsClient.reconnectTimer !== timer) return;
      WsClient.reconnectTimer = null;
      for (const client of WsClient.clients) {
        if (client.canReconnect?.(session.user.id) === false) return;
      }
      if (WsClient.clients.size && !WsClient.socket) WsClient.open();
    }, delay);
    WsClient.reconnectTimer = timer;
  }
}
