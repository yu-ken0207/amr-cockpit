import { describe, expect, it } from "vitest";
import type { Vec2 } from "../../api/protocol";
import { insertPoint, jumps, lengthOf, nearest, newLeg, removePoint, reverse, shift, splitAt } from "./planPath";

const L = (...pts: Vec2[]) => newLeg(pts);

describe("a plan's legs", () => {
  it("finds the nearest place on a leg and puts a point in there", () => {
    const leg = L([0, 0], [4, 0], [4, 3]);
    const n = nearest(leg.points, [3.9, 1.5]);
    expect(n.seg).toBe(1);
    expect(n.at).toEqual([4, 1.5]);
    expect(n.d).toBeCloseTo(0.1);
    expect(insertPoint(leg, n.seg, n.at).points).toEqual([[0, 0], [4, 0], [4, 1.5], [4, 3]]);
  });
  it("keeps at least two points", () => {
    expect(removePoint(L([0, 0], [1, 0], [2, 0]), 1)!.points).toEqual([[0, 0], [2, 0]]);
    expect(removePoint(L([0, 0], [1, 0]), 0)).toBeNull();
  });
  it("cuts a leg in two at an inner point, both with its settings, and turns one round", () => {
    const leg = { ...L([0, 0], [1, 0], [2, 0], [3, 0]), speed: 0.1, photograph: false };
    const two = splitAt([leg], 0, 2);
    expect(two.map((l) => l.points)).toEqual([[[0, 0], [1, 0], [2, 0]], [[2, 0], [3, 0]]]);
    expect(two.every((l) => l.speed === 0.1 && !l.photograph)).toBe(true);
    expect(splitAt([leg], 0, 0)).toEqual([leg]); // not at an end
    expect(reverse(leg).points[0]).toEqual([3, 0]);
    expect(lengthOf(leg.points)).toBe(3);
  });
  it("moves a leg in the tour and shows where the robot finds its own way", () => {
    const a = L([0, 0], [1, 0]), b = L([1.1, 0], [2, 0]), c = L([5, 5], [6, 5]);
    expect(jumps([a, b, c])).toEqual([[[2, 0], [5, 5]]]); // b goes on from a; c is elsewhere
    expect(shift([a, b, c], 2, -1)).toEqual([a, c, b]);
    expect(shift([a, b, c], 0, -1)).toEqual([a, b, c]);
  });
});
