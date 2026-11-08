import { describe, expect, it } from "vitest";
import type { CameraInfo, CameraSpec, Footprint } from "../../api/protocol";
import { bodyEdges, coverTransform, drawnLength, pathPoints, project, shownSpeed } from "./projection";

const PINHOLE: CameraInfo = { width: 1280, height: 720, K: [500, 0, 640, 0, 500, 360, 0, 0, 1], D: [0, 0, 0, 0, 0] };
const FRONT: CameraSpec = { id: "front", role: "front", mount_x: 0.22, height: 0.09 };
const BACK: CameraSpec = { id: "back", role: "back", mount_x: -0.14, height: 0.09 };
const FP: Footprint = { x0: -0.15, x1: 0.237, y0: -0.12, y1: 0.12 };

describe("project", () => {
  it("puts a floor point straight ahead on the center line, below the horizon", () => {
    const p = project(FRONT, PINHOLE, 1.22, 0)!;
    expect(p[0]).toBeCloseTo(640);
    expect(p[1]).toBeCloseTo(405);
  });
  it("moves farther points toward the horizon", () => {
    expect(project(FRONT, PINHOLE, 3, 0)![1]).toBeLessThan(project(FRONT, PINHOLE, 0.5, 0)![1]);
  });
  it("puts points on the left in the left half", () => {
    expect(project(FRONT, PINHOLE, 1, 0.3)![0]).toBeLessThan(640);
  });
  it("skips points behind the camera", () => {
    expect(project(FRONT, PINHOLE, 0.1, 0)).toBeNull();
  });
  it("lets the rear camera see behind the robot", () => {
    expect(project(BACK, PINHOLE, -0.8, 0)![0]).toBeCloseTo(640);
    expect(project(BACK, PINHOLE, 0.5, 0)).toBeNull();
  });
});

describe("pathPoints", () => {
  it("goes straight", () => {
    const last = pathPoints(0.2, 0, 1).at(-1)!;
    expect(last[0]).toBeCloseTo(1, 1);
    expect(last[1]).toBeCloseTo(0);
  });
  it("bends left for positive turn rate", () => {
    expect(pathPoints(0.2, 0.5, 1).at(-1)![1]).toBeGreaterThan(0);
  });
  it("goes backwards when reversing", () => {
    expect(pathPoints(-0.05, 0, 0.3).at(-1)![0]).toBeCloseTo(-0.3, 1);
  });
});

describe("turning in place", () => {
  it("bends the lines toward the turn instead of curling them into a knot", () => {
    expect(shownSpeed(0, false)).toBe(0.15);
    expect(shownSpeed(0.25, false)).toBe(0.25);
    expect(shownSpeed(0, true)).toBe(-0.15);
    const v = shownSpeed(0, false), len = drawnLength(v, 0.4, 1.2);
    expect(len).toBeLessThan(1.2);
    expect(Math.abs(pathPoints(v, 0.4, len).at(-1)![2])).toBeLessThanOrEqual(Math.PI / 2 + 0.06);
  });
  it("draws the full length when going straight or turning gently", () => {
    expect(drawnLength(0.2, 0, 1.2)).toBe(1.2);
    expect(drawnLength(0.2, 0.1, 1.2)).toBe(1.2);
  });
});

describe("bodyEdges", () => {
  it("returns the front corners, 12 cm to each side", () => {
    expect(bodyEdges(FP, [0, 0, 0], false)).toEqual([[0.237, 0.12], [0.237, -0.12]]);
  });
  it("returns the rear corners when reversing", () => {
    expect(bodyEdges(FP, [0, 0, 0], true)[0][0]).toBe(-0.15);
  });
});

describe("coverTransform", () => {
  it("maps the image center to the screen center", () => {
    expect(coverTransform(PINHOLE, 1440, 900, false)([640, 360])).toEqual([720, 450]);
  });
  it("mirrors for the rear-view mirror", () => {
    expect(coverTransform(PINHOLE, 1440, 900, true)([0, 360])[0]).toBeGreaterThan(1440);
  });
});
