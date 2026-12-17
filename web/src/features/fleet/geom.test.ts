import { describe, expect, it } from "vitest";
import type { MapInfo } from "../../api/protocol";
import { alignToRef, apply, fit, invert, mul, pixelsToMap } from "./geom";

const MAP = { width: 200, height: 100, resolution: 0.05, origin_x: -1, origin_y: -2 } as MapInfo;

describe("fleet geometry", () => {
  it("puts a map's corners where its origin and size say", () => {
    const m = pixelsToMap(MAP);
    expect(apply(m, 0, 100)).toEqual([-1, -2]); // bottom left pixel row: the origin
    expect(apply(m, 200, 0)).toEqual([9, 3]);
  });

  it("fits the reference map into the canvas, keeping its shape", () => {
    const v = fit(MAP, 400, 400);
    const near = (p: [number, number], q: [number, number]) => p.forEach((v, i) => expect(v).toBeCloseTo(q[i] ?? NaN));
    near(apply(v, -1, -2), [0, 300]); // 2 canvas pixels per map pixel, centred
    near(apply(v, 9, 3), [400, 100]);
    const [x, y] = apply(invert(v), 200, 200);
    expect(x).toBeCloseTo(4);
    expect(y).toBeCloseTo(0.5);
  });

  it("turns and moves a robot's map onto the reference one", () => {
    const [x, y] = apply(alignToRef({ x: 10, y: -2, theta: Math.PI / 2 }), 1, 0);
    expect(x).toBeCloseTo(10);
    expect(y).toBeCloseTo(-1);
    const both = mul(alignToRef({ x: 1, y: 0, theta: 0 }), alignToRef({ x: 0, y: 1, theta: 0 }));
    expect(apply(both, 0, 0)).toEqual([1, 1]);
  });
});
