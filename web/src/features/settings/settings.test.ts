import { describe, expect, it } from "vitest";
import type { PatrolSettings } from "../../api/protocol";
import { toUpdate, within } from "./settings";

const doc = {
  events: [], compare: { min_size: 0.15, judged: 10, looks: false, live: false, persist: true },
  hours: { days: [0, 1, 2, 3, 4], start: "07:00", end: "20:00", holidays: [] },
  sentry: { scheduled: true } as unknown as PatrolSettings["sentry"],
  guard: { home_at: 30 } as unknown as PatrolSettings["guard"],
  discord: { webhook_set: true, webhook_hint: "…abcd", mention: "@here", link: "", summary: true, foreign: false, offline: true, language: "en" },
} as PatrolSettings;

describe("saving the settings", () => {
  it("sends all of them, in the page's language, keeping the stored webhook", () => {
    const u = toUpdate(doc, "zh-TW");
    expect(u).toMatchObject({ mention: "@here", foreign: false, language: "zh-TW", webhook: null, compare: doc.compare });
  });

  it("sends a new webhook only when one is given", () => {
    expect(toUpdate(doc, "en", "https://discord.com/api/webhooks/0/example-token").webhook).toBe("https://discord.com/api/webhooks/0/example-token");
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
