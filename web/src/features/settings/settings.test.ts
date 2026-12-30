import { describe, expect, it } from "vitest";
import type { PatrolSettings } from "../../api/protocol";
import { orderWhen } from "../assistant/steps";
import { levels, sectionsFor, toUpdate, within } from "./settings";

const doc = {
  events: [], compare: { min_size: 0.15, judged: 10, looks: false, live: false, persist: true },
  hours: { days: [0, 1, 2, 3, 4], start: "07:00", end: "20:00", holidays: [] },
  sentry: { scheduled: true } as unknown as PatrolSettings["sentry"],
  guard: { home_at: 30 } as unknown as PatrolSettings["guard"],
  messages: { link: "http://robot:8960", digest: "07:00", foreign: false, offline: true, language: "en" },
  incidents: { kinds: ["person_down", "smoke_fire"], remind_min: 5, reminders: 3, escalate_to: null },
} as PatrolSettings;

describe("saving the settings", () => {
  it("sends all of them, messages in the page's language", () => {
    const u = toUpdate(doc, "zh-TW");
    expect(u).toMatchObject({ messages: { link: "http://robot:8960", foreign: false, language: "zh-TW" }, compare: doc.compare,
      incidents: doc.incidents });
  });
});

describe("the sections", () => {
  it("are all for an admin, their own account and screen for the others", () => {
    expect(sectionsFor("admin")).toContain("notify");
    expect(sectionsFor("operator")).toEqual(["orders", "memory", "shortcuts", "phone", "accounts", "display"]);
    expect(sectionsFor("viewer")).toEqual(["phone", "accounts", "display"]);
  });

  it("are in two levels when there are many, none left out", () => {
    const all = sectionsFor("admin"), { first, more } = levels(all);
    expect(first).toEqual(["notify", "display", "phone"]);
    expect([...first, ...more].sort()).toEqual([...all].sort());
    expect(levels(sectionsFor("viewer"))).toEqual({ first: sectionsFor("viewer"), more: [] });
  });
});

describe("a typed number", () => {
  it("is kept within its bounds and steps", () => {
    expect(within("0.47", 0.2, 1, 0.05)).toBe(0.45);
    expect(within("3", 0.2, 1, 0.05)).toBe(1);
    expect(within("0", 1, 120, 1)).toBe(1);
  });

  it("is nothing when it is not a number", () => {
    expect(within("", 1, 5, 0.5)).toBeNull();
    expect(within("abc", 1, 5, 0.5)).toBeNull();
  });
});

describe("when a standing order is carried out", () => {
  const t = (k: string, p?: Record<string, string | number>) => `${k.replace("orders.when.", "")} ${Object.values(p ?? {}).join(" ")}`.trim();
  it("is said by its days, its date, somebody or the battery", () => {
    const all = { times: [], days: [], date: null, hours: "any" as const, below: null };
    const at = { ...all, kind: "time" as const, times: ["09:00"] };
    expect(orderWhen(at, t, "en")).toBe("daily 09:00");
    expect(orderWhen({ ...at, days: [0, 1, 2, 3, 4] }, t, "en")).toBe("days Mon–Fri 09:00");
    expect(orderWhen({ ...at, days: [5, 0] }, t, "en")).toBe("days Mon, Sat 09:00");
    expect(orderWhen({ ...at, date: "2026-03-02" }, t, "en")).toBe("date 2026-03-02 09:00");
    expect(orderWhen({ ...all, kind: "person", hours: "after_hours" }, t, "en")).toBe("personLate");
    expect(orderWhen({ ...all, kind: "battery", below: 30 }, t, "en")).toBe("battery 30");
  });
});
