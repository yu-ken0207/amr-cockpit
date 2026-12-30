import { describe, expect, it } from "vitest";
import type { PatrolRoute, PatrolRun } from "../../api/protocol";
import { dirKey, lookAt, nextRun, nextStart, routeStatus, shortWhen } from "./logic";
import { lookAsker } from "./events";

const route = (over: Partial<PatrolRoute>): PatrolRoute => ({
  id: "r", name: "n", map_id: "m", stops: [], trial: null, validated: false, look: null,
  options: { trail: true, people: true, obstacles: true, light: true },
  schedule: { enabled: false, times: [], days: [0, 1, 2, 3, 4], skip: [] }, ...over,
});

describe("patrol routes", () => {
  it("names headings by compass point (map frame: 0 is east, counter-clockwise)", () => {
    expect(dirKey(0)).toBe("dir.0");
    expect(dirKey(Math.PI / 2)).toBe("dir.2");
    expect(dirKey(-Math.PI / 2)).toBe("dir.6");
    expect(dirKey(Math.PI)).toBe("dir.4");
    expect(dirKey(-Math.PI)).toBe("dir.4");
  });
  it("says what a route needs before it can run on a schedule", () => {
    expect(routeStatus(route({})).key).toBe("patrol.status.needsTrial");
    expect(routeStatus(route({ trial: { run: "x", at: 0, geometry: "g" } })).key).toBe("patrol.status.stale");
    expect(routeStatus(route({ validated: true })).key).toBe("patrol.status.ready");
    expect(routeStatus(route({ validated: true, schedule: { enabled: true, times: ["22:00"], days: [0], skip: [] } })).key)
      .toBe("patrol.status.scheduled");
  });
});

describe("next scheduled run", () => {
  const sched = (over: Partial<PatrolRoute["schedule"]>) =>
    route({ validated: true, schedule: { enabled: true, times: ["09:30", "22:00"], days: [0, 1, 2, 3, 4], skip: [], ...over } });
  it("is the next time on a day it runs", () => {
    const fri = new Date(2026, 10, 13, 10, 0); // Friday 10:00
    expect(nextRun(sched({}), fri)).toEqual(new Date(2026, 10, 13, 22, 0));
    const friNight = new Date(2026, 10, 13, 23, 0);
    expect(nextRun(sched({}), friNight)).toEqual(new Date(2026, 10, 16, 9, 30)); // over the weekend to Monday
  });
  it("skips listed dates and needs the schedule on and a valid trial", () => {
    const fri = new Date(2026, 10, 13, 23, 0);
    expect(nextRun(sched({ skip: ["2026-11-16"] }), fri)).toEqual(new Date(2026, 10, 17, 9, 30));
    expect(nextRun(sched({ enabled: false }), fri)).toBeNull();
    expect(nextRun(route({ validated: false, schedule: { enabled: true, times: ["09:30"], days: [0], skip: [] } }), fri)).toBeNull();
  });
  it("takes a capture plan's single times too, whichever comes first", () => {
    const s = { enabled: true, times: ["22:00"], days: [0, 1, 2, 3, 4, 5, 6], skip: [] as string[], once: [] as string[] };
    const wed = new Date(2026, 10, 11, 12, 0);
    expect(nextStart({ ...s, once: ["2026-11-11T13:30", "2026-11-10T09:00"] }, wed)).toEqual(new Date(2026, 10, 11, 13, 30));
    expect(nextStart({ ...s, once: ["2026-11-20T08:00"] }, wed)).toEqual(new Date(2026, 10, 11, 22, 0));
    expect(nextStart({ ...s, times: [], once: ["2026-11-20T08:00"] }, wed)).toEqual(new Date(2026, 10, 20, 8, 0));
    expect(nextStart({ ...s, times: [], once: ["2026-11-10T08:00"] }, wed)).toBeNull(); // passed
    expect(shortWhen(new Date(2026, 10, 20, 8, 5))).toBe("11/20 08:05");
  });
});

describe("what needs a look", () => {
  const run = (over: Partial<PatrolRun>): PatrolRun => ({
    id: "20261109-010000", route: "r", name: "R", map_id: null, trial: false, trigger: "schedule", started: 100, ended: 200,
    outcome: "completed", reason: null, stops: [], docked: true, distance: 10, findings: [], baseline: false, coverage: null, compared: 0, changes: [],
    trail_cleared: false, annotations: [], seen: [], looks: [], onboard: false, ...over,
  });
  it("a clean run needs nothing; a stopped one or one away from the dock does", () => {
    expect(lookAt(run({}))).toBe(0);
    expect(lookAt(run({ outcome: "incomplete" }))).toBe(200);
    expect(lookAt(run({ docked: false }))).toBe(200);
    expect(lookAt(run({ outcome: "running", ended: null }))).toBe(0);
  });
  it("an agent's abnormal verdict counts from when it was given", () => {
    const a = { target: "s0", kind: "stop" as const, by: "vlm", note: "", severity: null, at: 500, event: null, x: null, y: null };
    expect(lookAt(run({ annotations: [{ ...a, verdict: "normal" }] }))).toBe(0);
    expect(lookAt(run({ annotations: [{ ...a, verdict: "abnormal", severity: "high" }] }))).toBe(500);
  });
});

describe("lookAsker", () => {
  it("tells an agent's ask from an event's reaction", () => {
    expect(lookAsker("agent:vlm")).toEqual({ agent: "vlm" });
    expect(lookAsker("person_down")).toEqual({ event: "person_down" });
  });
});
