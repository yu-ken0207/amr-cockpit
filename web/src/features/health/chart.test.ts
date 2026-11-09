import { describe, expect, it } from "vitest";
import type { HealthPoint } from "../../api/protocol";
import { batteryPath, runs, ticks } from "./chart";

const p = (t: number, battery: number | null, more: Partial<HealthPoint> = {}): HealthPoint =>
  ({ t, battery, up: 1, charging: 0, patrol: 0, error: 0, ...more });

describe("the health chart", () => {
  it("joins readings a step apart and breaks the line where they are missing", () => {
    const pts = [p(0, 100), p(60, 50), p(120, null), p(180, 50), p(600, 0)];
    const d = batteryPath(pts, 0, 600, 60, 600, 100);
    expect(d).toBe("M30.0,0.0L90.0,50.0M210.0,50.0M630.0,100.0");
  });

  it("finds runs of steps where something held", () => {
    const pts = [p(0, 1), p(60, 1, { charging: 1 }), p(120, 1, { charging: 0.8 }), p(180, 1), p(240, 1, { charging: 1 })];
    expect(runs(pts, (q) => q.charging >= 0.5, 0, 300, 60, 300)).toEqual([[60, 180], [240, 300]]);
    expect(runs([p(0, 1, { charging: 1 }), p(600, 1, { charging: 1 })], (q) => q.charging >= 0.5, 0, 660, 60, 660))
      .toEqual([[0, 60], [600, 660]]); // no record in between: not one long run
  });

  it("labels round times", () => {
    const day = ticks(0, 86400, 6);
    expect(day.length).toBeGreaterThanOrEqual(4);
    expect(new Set(day.map((t) => (t - day[0]!) % (6 * 3600))).size).toBe(1); // evenly spaced
  });
});
