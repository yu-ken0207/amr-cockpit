import { describe, expect, it } from "vitest";
import { settled, springStep, type Spring } from "./spring";

function run(target: number, seconds: number, response = 0.35) {
  let s: Spring = { value: 0, velocity: 0 };
  let peak = 0;
  for (let t = 0; t < seconds; t += 1 / 60) {
    s = springStep(s, target, 1 / 60, response);
    peak = Math.max(peak, s.value);
  }
  return { s, peak };
}

describe("springStep", () => {
  it("reaches the target without overshooting", () => {
    const { s, peak } = run(1, 2);
    expect(s.value).toBeCloseTo(1, 3);
    expect(peak).toBeLessThanOrEqual(1.0001);
    expect(settled(s, 1, 1e-3)).toBe(true);
  });
  it("moves gradually: only partway there after a quarter of the response time", () => {
    const { s } = run(1, 0.35 / 4);
    expect(s.value).toBeGreaterThan(0.3);
    expect(s.value).toBeLessThan(0.75);
  });
  it("stays stable with a long frame", () => {
    let s: Spring = { value: 0, velocity: 0 };
    for (let i = 0; i < 20; i++) s = springStep(s, 1, 0.5);
    expect(Math.abs(s.value - 1)).toBeLessThan(0.05);
  });
});
