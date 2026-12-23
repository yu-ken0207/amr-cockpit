import { describe, expect, it } from "vitest";
import { arrivalYaw, SIDES } from "./pin";

describe("the heading a place is kept with", () => {
  it("is that of the last stretch of the way there", () => {
    expect(arrivalYaw([[0, 0], [2, 0], [2, 3]])).toBeCloseTo(Math.PI / 2);
    expect(arrivalYaw([[0, 0], [-2, 0], [-2.01, 0]])).toBeCloseTo(Math.PI); // the last few centimetres say nothing
    expect(arrivalYaw([])).toBe(0);
  });

  it("is a side of the map when one is chosen", () => {
    const yaw = (k: string) => Number(SIDES.find((s) => s.key === k)!.yaw);
    expect([yaw("right"), yaw("up"), yaw("down")]).toEqual([0, Math.PI / 2, -Math.PI / 2]);
  });
});
