import { describe, expect, it } from "vitest";
import type { UiKey } from "../../i18n";
import { zhTW } from "../../i18n/zh-TW";
import { changedLines, plannedLines } from "./changed";

const t = (k: UiKey, p: Record<string, string | number> = {}) =>
  Object.entries(p).reduce((s, [n, v]) => s.replaceAll(`{${n}}`, String(v)), (zhTW as Record<string, string>)[k] ?? k);

describe("what is different this time", () => {
  it("says each with what it is otherwise", () => {
    expect(changedLines([{ key: "wait_s", now: 600, was: 300 }, { key: "speak", now: false, was: true }, { key: "lead_m", now: 2, was: 1.5 }],
      [{ place: "meeting", every_min: 5, name: "會議室" }], t)).toEqual([
      "「會議室」至少每 5 分鐘查看一次", "等候 10 分鐘（平時 5 分鐘）", "說話 關閉（平時 開啟）", "領先距離 2 公尺（平時 1.5 公尺）"]);
  });
  it("is said of a step before it runs", () => {
    expect(plannedLines({ areas: [{ place: "meeting", every_min: 30, name: "會議室" }], rest_min: 20 }, t)).toEqual([
      "「會議室」至少每 30 分鐘查看一次", "休息 20 分鐘"]);
    expect(plannedLines({}, t)).toEqual([]);
  });
});
