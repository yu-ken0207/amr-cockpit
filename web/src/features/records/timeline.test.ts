import { expect, test } from "vitest";
import type { DriveSummary, Incident, PatrolRun, SentrySession } from "../../api/protocol";
import { keyOf, timeline, unlooked, type Entry, type Kept } from "./timeline";

const NONE: Kept = { runs: [], incidents: null, sentries: null, guards: null, photos: null, drives: null, finds: null, deliveries: null, captures: null };
const t = (k: string, p?: Record<string, string | number>) => `${k}${p ? JSON.stringify(p) : ""}`;

test("all kinds come in one list, the newest first, and what is older than asked is left out", () => {
  const got = timeline({
    ...NONE,
    runs: [{ id: "r", name: "Office", started: 100, ended: 160, outcome: "incomplete", docked: true, trial: false, findings: [], annotations: [],
      changes: [], stops: [{ state: "reached", photos: ["a b.jpg"] }, { state: "skipped", name: "Lift", photos: [] }] } as unknown as PatrolRun],
    incidents: [{ id: "i", title: "Somebody on the floor", where: "Hall", at: 300, state: "open", photo: "/api/x.jpg" } as Incident],
    sentries: [{ id: "s", started: 200, outcome: "done", events: [], seen: 3, points: 4 } as unknown as SentrySession],
    drives: [{ id: "d", started: 10, ended: 200, distance: 41.6, by: "", estops: 0 } as DriveSummary],
  }, t, 50);
  expect(got.map((e) => [e.group, e.id, e.look])).toEqual([["incident", "i", true], ["watch", "s", false], ["patrol", "r", true]]);
  expect(got[0]!.photo).toBe("api/x.jpg"); // no leading slash: the page may be one of several robots'
  expect(got[2]!.photo).toBe("api/patrol/runs/r/photos/a%20b.jpg");
  expect(got[2]!.title).toContain("Lift"); // which stop was missed
});

test("what was looked at is hidden, but never an incident still open", () => {
  const e = (id: string, group: Entry["group"], look: boolean) => ({ id, group, look, tag: "incident.title" }) as Entry;
  const all = [e("open", "incident", true), e("closed", "incident", false), e("new", "photo", false)];
  expect(unlooked(all, new Set([keyOf(all[0]!), keyOf(all[1]!)])).map((x) => x.id)).toEqual(["open", "new"]);
});

test("a stop closed after hours is not missed, and a sentry that has looked nowhere does not say all is well", () => {
  const closed = { state: "skipped", name: "Meeting room", reason: { code: "goal_after_hours", params: {} }, photos: [] };
  const got = timeline({
    ...NONE,
    runs: [{ id: "r", name: "Office", started: 100, ended: 160, outcome: "incomplete", docked: true, trial: false, findings: [], annotations: [],
      changes: [], stops: [{ state: "reached", photos: [] }, closed] } as unknown as PatrolRun],
    sentries: [{ id: "s", started: 50, outcome: "stopped", events: [], seen: 0, points: 14 } as unknown as SentrySession],
  }, t);
  expect(got[0]!.title).toContain("patrol.outcome.completed");
  expect(got[0]!.look).toBe(false);
  expect(got[1]!.title).toContain("records.sentry.nowhere");
});
