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
const SILENT_MS = 6000;

export function isOwner(s: LinkSnapshot): boolean {
  return !!s.state && !!s.hello && s.state.teleop.owner === s.hello.you;
}

/** Whether this page's role lets it run the robot (a viewer only watches, and may press the emergency stop). */
export function mayRun(s: LinkSnapshot): boolean {
  return !!s.hello && s.hello.user.role !== "viewer";
}

export function canAct(s: LinkSnapshot): boolean {
  return s.connected && mayRun(s) && !!s.state && (!s.state.teleop.owner || isOwner(s));
}

/** The WebSocket to the server: reconnects on its own, measures round-trip time once a second. */
export class RobotLink {
  private ws: WebSocket | null = null;
  private snap: LinkSnapshot = { connected: false, auth: "unknown", hello: null, state: null, rtt: null, versionMismatch: false };
  private changeListeners = new Set<() => void>();
  private resultListeners = new Set<Listener<ResultMsg>>();
  private tofListeners = new Set<Listener<ArrayBuffer>>();
  private openListeners = new Set<() => void>();
  private retry: number | undefined;

  private heard = 0; // when the cockpit last said anything (performance.now)
  private asked = 0; // when the connection was last asked for

  start(): void {
    this.connect();
    setInterval(() => {
      this.watch(performance.now());
      this.send({ t: "ping", ts: performance.now() });
    }, 1000);
  }

  /** The state comes ten times a second. A phone that walked out of the Wi-Fi has a connection that is neither closed nor
   *  alive, for minutes: the page would go on showing the last state, and a stop pressed there would go nowhere. */
  watch(now: number): void {
    if (!this.snap.connected) { // asked for and never answered: the browser would wait for minutes
      if (this.ws?.readyState === WebSocket.CONNECTING && now - this.asked >= SILENT_MS) this.reconnect();
      return;
    }
    if (now - this.heard < SILENT_MS) return;
    this.update({ connected: false, state: null });
    this.reconnect();
  }

  /** Connect again right away, for example after signing in. */
  reconnect(): void {
    window.clearTimeout(this.retry);
    const old = this.ws;
    this.ws = null; // its closing is not news: the next one is on its way
    old?.close();
    this.connect();
  }

  get snapshot(): LinkSnapshot {
    return this.snap;
  }

  get isOwner(): boolean {
    return isOwner(this.snap);
  }

  /** This page may send commands that need control: its role may, and it has control, or nobody does. */
  get canAct(): boolean {
    return canAct(this.snap);
  }

  /** False when there is no connection to send it on. */
  send(msg: ClientMsg): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  /**
   * Send a command that needs control. Opening the page only watches; the first command taken while nobody
   * has control takes it (the server handles one page's messages in order). False when someone else has it, or it could not be sent.
   */
  act(msg: ClientMsg): boolean {
    if (!this.canAct) return false;
    if (!this.isOwner) this.send({ t: "take" });
    return this.send(msg);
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
    const url = new URL("ws", location.href); // beside the page: /ws, or /r/<id>/ws among several robots
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    this.asked = performance.now();
    let states = 0; // state messages on this connection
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
      if (this.ws !== ws) return;
      this.heard = performance.now();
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
        case "state":
          this.update({ state: msg });
          ws.send(JSON.stringify({ t: "state_seen", n: ++states } satisfies ClientMsg)); // the next may go (pacing.py)
          break;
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
