import { describe, expect, it } from "vitest";
import type { Footprint } from "../../api/protocol";
import { sectorDistances, zoneColor } from "./radar";

const FP: Footprint = { x0: -0.15, x1: 0.237, y0: -0.12, y1: 0.12 };

describe("sectorDistances", () => {
  it("sorts points by side and measures from the body outline", () => {
    const d = sectorDistances([[0.537, 0], [0, 0.42], [-0.45, 0], [0, -0.22]], FP);
    expect(d.front).toBeCloseTo(0.3);
    expect(d.left).toBeCloseTo(0.3);
    expect(d.back).toBeCloseTo(0.3);
    expect(d.right).toBeCloseTo(0.1);
  });
  it("keeps the nearest per side and ignores far points", () => {
    expect(sectorDistances([[0.8, 0], [0.5, 0], [3, 0]], FP).front).toBeCloseTo(0.263);
    expect(sectorDistances([[3, 0]], FP).front).toBeNull();
  });
});

describe("zoneColor", () => {
  it("gets redder when closer", () => {
    expect(zoneColor(0.1)).toBe("#ff453a");
    expect(zoneColor(0.3)).toBe("#ffd60a");
    expect(zoneColor(null)).toContain("rgba");
  });
});
