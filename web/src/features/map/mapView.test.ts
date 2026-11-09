import { describe, expect, it } from "vitest";
import type { MapInfo } from "../../api/protocol";
import { angleDiff, centerKeeping, fitPpm, makeView, mapCenter } from "./mapView";

const MAP: MapInfo = { map_id: "m", width: 800, height: 600, resolution: 0.05, origin_x: -10, origin_y: -5, image: "", occupancy: "" };

describe("makeView", () => {
  it("puts the center in the middle, y up is up on screen", () => {
    const v = makeView(400, 300, 10, mapCenter(MAP));
    expect(v.toCanvas(10, 10)).toEqual([200, 150]);
    expect(v.toCanvas(10, 11)[1]).toBe(140);
  });
  it("converts back and forth, also when rotated", () => {
    for (const rot of [0, 0.7, -2.5]) {
      const v = makeView(400, 300, 17, [3, -2], rot);
      const [x, y] = v.toWorld(...v.toCanvas(1.25, 4.5));
      expect(x).toBeCloseTo(1.25);
      expect(y).toBeCloseTo(4.5);
    }
  });
  it("heading up: a point ahead of the robot is straight above it", () => {
    const yaw = 0.9, at: [number, number] = [2, 3];
    const v = makeView(400, 300, 20, at, Math.PI / 2 - yaw);
    const [px, py] = v.toCanvas(at[0] + Math.cos(yaw), at[1] + Math.sin(yaw));
    expect(px).toBeCloseTo(200);
    expect(py).toBeCloseTo(130);
  });
  it("draws map image pixels where toCanvas puts them", () => {
    const v = makeView(400, 300, 13, [1, 2], 0.6);
    const [a, b, c, d, e, f] = v.imageTransform(MAP);
    const j = 250, i = 100; // image column, row
    const x = MAP.origin_x + j * MAP.resolution, y = MAP.origin_y + (MAP.height - i) * MAP.resolution;
    const [px, py] = v.toCanvas(x, y);
    expect(a * j + c * i + e).toBeCloseTo(px);
    expect(b * j + d * i + f).toBeCloseTo(py);
  });
  it("fits the whole map", () => {
    expect(fitPpm(MAP, 400, 300)).toBeCloseTo(10);
  });
});

describe("angleDiff", () => {
  it("goes the short way round", () => {
    expect(angleDiff(3.1, -3.1)).toBeCloseTo(-0.0832, 3);
  });
});

describe("pinching the map", () => {
  it("keeps the spot between the fingers under them at the new scale", () => {
    const W = 800, H = 600, ppm = 40, world: [number, number] = [3, -2];
    const center = centerKeeping(world, 600, 150, W, H, ppm);
    const [x, y] = makeView(W, H, ppm, center).toCanvas(...world);
    expect(x).toBeCloseTo(600, 9);
    expect(y).toBeCloseTo(150, 9);
  });
});
