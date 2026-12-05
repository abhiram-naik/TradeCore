// One shared WebSocket for the whole app. Components subscribe to channels;
// the manager reference-counts subscriptions, reconnects with backoff and
// re-subscribes after a reconnect.
type Handler = (msg: { channel: string; type?: string; data: unknown }) => void;

class WsManager {
  private ws: WebSocket | null = null;
  private handlers = new Map<string, Set<Handler>>();
  private token: string | null = null;
  private retry = 0;
  private timer: number | null = null;
  private statusListeners = new Set<(up: boolean) => void>();
  connected = false;

  setToken(token: string | null) {
    if (token === this.token && this.ws) return;
    this.token = token;
    this.ws?.close();
    this.ws = null;
    this.connect();
  }

  onStatus(fn: (up: boolean) => void) {
    this.statusListeners.add(fn);
    fn(this.connected);
    return () => this.statusListeners.delete(fn);
  }

  private setConnected(up: boolean) {
    this.connected = up;
    this.statusListeners.forEach((f) => f(up));
  }

  private connect() {
    if (this.timer) window.clearTimeout(this.timer);
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const qs = this.token ? `?token=${encodeURIComponent(this.token)}` : "";
    const ws = new WebSocket(`${proto}://${location.host}/ws${qs}`);
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.setConnected(true);
      const chans = [...this.handlers.keys()];
      if (chans.length) ws.send(JSON.stringify({ op: "subscribe", channels: chans }));
    };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      this.handlers.get(msg.channel)?.forEach((h) => h(msg));
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.setConnected(false);
      const delay = Math.min(10_000, 500 * 2 ** this.retry++);
      this.timer = window.setTimeout(() => this.connect(), delay);
    };
  }

  subscribe(channel: string, h: Handler): () => void {
    let set = this.handlers.get(channel);
    if (!set) {
      set = new Set();
      this.handlers.set(channel, set);
      if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ op: "subscribe", channels: [channel] }));
    }
    set.add(h);
    if (!this.ws) this.connect();
    return () => {
      set!.delete(h);
      if (set!.size === 0) {
        this.handlers.delete(channel);
        if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ op: "unsubscribe", channels: [channel] }));
      }
    };
  }
}

export const wsManager = new WsManager();
