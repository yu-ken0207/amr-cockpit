import { PROTOCOL_VERSION, type ClientMsg, type HelloMsg, type ResultMsg, type ServerMsg, type StateMsg } from "./protocol";

export type AuthState = "unknown" | "ok" | "required" | "forbidden";

export interface LinkSnapshot {
  connected: boolean;
  auth: AuthState;
  hello: HelloMsg | null;
  state: StateMsg | null;
  rtt: number | null;
  versionMismatch: boolean;
}

type Listener<T> = (value: T) => void;

// Close codes the server uses to refuse a connection
const UNAUTHORIZED = 4401;
const FORBIDDEN = 4403;

/** The WebSocket to the server: reconnects on its own, measures round-trip time once a second. */
export class RobotLink {
  private ws: WebSocket | null = null;
  private snap: LinkSnapshot = { connected: false, auth: "unknown", hello: null, state: null, rtt: null, versionMismatch: false };
  private changeListeners = new Set<() => void>();
  private resultListeners = new Set<Listener<ResultMsg>>();
  private tofListeners = new Set<Listener<ArrayBuffer>>();
  private openListeners = new Set<() => void>();
  private retry: number | undefined;

  start(): void {
    this.connect();
    setInterval(() => this.send({ t: "ping", ts: performance.now() }), 1000);
  }

  /** Connect again right away, for example after signing in. */
  reconnect(): void {
    window.clearTimeout(this.retry);
    this.ws?.close();
    this.connect();
  }

  get snapshot(): LinkSnapshot {
    return this.snap;
  }

  get isOwner(): boolean {
    const s = this.snap.state;
    return !!s && !!this.snap.hello && s.teleop.owner === this.snap.hello.you;
  }

  send(msg: ClientMsg): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  subscribe = (cb: () => void): (() => void) => {
    this.changeListeners.add(cb);
    return () => this.changeListeners.delete(cb);
  };

  onResult(cb: Listener<ResultMsg>): () => void {
    this.resultListeners.add(cb);
    return () => this.resultListeners.delete(cb);
  }

  onTof(cb: Listener<ArrayBuffer>): () => void {
    this.tofListeners.add(cb);
    return () => this.tofListeners.delete(cb);
  }

  onOpen(cb: () => void): () => void {
    this.openListeners.add(cb);
    return () => this.openListeners.delete(cb);
  }

  private update(patch: Partial<LinkSnapshot>): void {
    this.snap = { ...this.snap, ...patch };
    this.changeListeners.forEach((cb) => cb());
  }

  private connect(): void {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onclose = (ev) => {
      if (this.ws !== ws) return;
      if (ev.code === UNAUTHORIZED || ev.code === FORBIDDEN) {
        this.update({ connected: false, state: null, auth: ev.code === UNAUTHORIZED ? "required" : "forbidden" });
        return; // wait for sign-in
      }
      this.update({ connected: false, state: null });
      this.retry = window.setTimeout(() => this.connect(), 1000);
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") {
        this.tofListeners.forEach((cb) => cb(ev.data as ArrayBuffer));
        return;
      }
      const msg = JSON.parse(ev.data) as ServerMsg;
      switch (msg.t) {
        case "hello":
          this.update({ connected: true, auth: "ok", hello: msg, versionMismatch: msg.protocol !== PROTOCOL_VERSION });
          this.openListeners.forEach((cb) => cb());
          break;
        case "state": {
          const first = !this.snap.state;
          this.update({ state: msg });
          if (first && !msg.teleop.owner) this.send({ t: "take" });
          break;
        }
        case "pong":
          this.update({ rtt: Math.round(performance.now() - msg.ts) });
          break;
        case "result":
          this.resultListeners.forEach((cb) => cb(msg));
          break;
      }
    };
  }
}
