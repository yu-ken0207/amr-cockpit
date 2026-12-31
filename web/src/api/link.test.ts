import { describe, expect, it } from "vitest";
import { canAct, RobotLink, type LinkSnapshot } from "./link";
import type { HelloMsg, Role, StateMsg } from "./protocol";

const snap = (owner: string | null, connected = true, role: Role = "admin"): LinkSnapshot => ({
  connected, auth: "ok", rtt: null, versionMismatch: false,
  hello: { you: "me", user: { name: "", role, signed_in: false } } as HelloMsg,
  state: { teleop: { owner } } as StateMsg,
});

describe("control", () => {
  it("lets a page act when it has control or nobody has", () => {
    expect(canAct(snap(null))).toBe(true);
    expect(canAct(snap("me"))).toBe(true);
    expect(canAct(snap("someone"))).toBe(false);
    expect(canAct(snap(null, false))).toBe(false);
    expect(canAct(snap(null, true, "operator"))).toBe(true);
    expect(canAct(snap(null, true, "viewer"))).toBe(false);
  });

  it("only watches until the first command, which takes control", () => {
    const sent: string[] = [];
    const link = new RobotLink();
    link.send = (m) => { sent.push(m.t); return true; };
    Object.assign(link, { snap: snap(null) });
    expect(link.act({ t: "home" })).toBe(true);
    Object.assign(link, { snap: snap("me") });
    expect(link.act({ t: "cancel" })).toBe(true);
    Object.assign(link, { snap: snap("someone") });
    expect(link.act({ t: "home" })).toBe(false);
    expect(sent).toEqual(["take", "home", "cancel"]);
  });
});

describe("a silent connection", () => {
  it("is taken for lost once nothing came for a few seconds, and opened again", () => {
    const link = new RobotLink();
    let again = 0;
    link.reconnect = () => { again++; };
    Object.assign(link, { snap: snap("me"), heard: 1000 });
    link.watch(6900);
    expect(link.snapshot.connected).toBe(true);
    link.watch(7001);
    expect(link.snapshot).toMatchObject({ connected: false, state: null });
    link.watch(9000); // connecting: nothing to give up yet
    expect(again).toBe(1);
    expect(link.send({ t: "estop" })).toBe(false);
  });

  it("is asked for again when the answer never comes", () => {
    (globalThis as { WebSocket?: unknown }).WebSocket ??= { CONNECTING: 0, OPEN: 1 };
    const link = new RobotLink();
    let again = 0;
    link.reconnect = () => { again++; };
    Object.assign(link, { ws: { readyState: 0 }, asked: 1000 });
    link.watch(6900);
    expect(again).toBe(0);
    link.watch(7001);
    expect(again).toBe(1);
  });

  it("says that a command did not go", () => {
    const link = new RobotLink();
    link.send = () => false;
    Object.assign(link, { snap: snap("me") });
    expect(link.act({ t: "home" })).toBe(false);
  });
});
