import { describe, expect, it } from "vitest";
import { pushed } from "./stick";

describe("how far a touch stick is pushed", () => {
  it("drives nothing near the middle, then grows to full at the edge", () => {
    expect(pushed(0)).toBe(0);
    expect(pushed(0.1)).toBe(0); // inside the dead middle: a resting thumb does not creep
    expect(pushed(-0.15)).toBe(0);
    expect(pushed(0.575)).toBeCloseTo(0.5, 2);
    expect(pushed(-1)).toBe(1);
    expect(pushed(1.4)).toBe(1); // never past full
  });
});
