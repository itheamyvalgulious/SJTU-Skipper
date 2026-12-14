import type { WsEvent } from "./schemas";

export type WsHandler = (event: WsEvent) => void;

export class WsClient {
  private static socket: WebSocket | null = null;
  private static retryMs = 500;
  private static reconnectTimer: number | null = null;
  private static readonly clients = new Set<WsClient>();
  private readonly handlers = new Set<WsHandler>();
  constructor(
    private readonly onConnectionChange?: (connected: boolean) => void,
    private readonly refreshAccess?: (invalidated: boolean) => void,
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
    if (WsClient.clients.size && !this.refreshAccess) return;
    // The account owns the transport. Its views can remain mounted until Vue flushes.
    if (this.refreshAccess) {
      for (const client of WsClient.clients) client.onConnectionChange?.(false);
      WsClient.clients.clear();
    }
    if (WsClient.reconnectTimer !== null) window.clearTimeout(WsClient.reconnectTimer);
    WsClient.reconnectTimer = null;
    if (!WsClient.clients.size) WsClient.retryMs = 500;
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
      for (const client of WsClient.clients) {
        if (value.type === "access.updated") {
          if (client.refreshAccess) return client.refreshAccess(true);
        } else {
          for (const handler of client.handlers) handler(value);
        }
      }
    });
    socket.addEventListener("close", (event) => {
      if (WsClient.socket !== socket) return;
      WsClient.socket = null;
      for (const client of WsClient.clients) client.onConnectionChange?.(false);
      if (event.code === 4403 || event.code === 4401) {
        window.dispatchEvent(new CustomEvent("auth:unauthorized"));
      } else if (WsClient.clients.size) WsClient.scheduleReconnect();
    });
    socket.addEventListener("error", () => socket.close());
  }

  static scheduleReconnect(): void {
    if (!WsClient.clients.size || WsClient.reconnectTimer !== null) return;
    const delay = WsClient.retryMs;
    WsClient.retryMs = Math.min(WsClient.retryMs * 2, 30_000);
    const timer = window.setTimeout(() => {
      if (WsClient.reconnectTimer !== timer) return;
      WsClient.reconnectTimer = null;
      for (const client of WsClient.clients) {
        if (client.refreshAccess) return client.refreshAccess(false);
      }
    }, delay);
    WsClient.reconnectTimer = timer;
  }
}
