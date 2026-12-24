import { describe, expect, it } from "vitest";
import type { CameraInfo, CameraSpec, Footprint } from "../../api/protocol";
import {
  bodyEdges, coverTransform, decodeGrid, densify, displayPath, inside, occluder, pathPoints, project, stopIndex, toMapFrame,
  toRobotFrame, uncoverTransform, unproject, wallBetween, type Grid,
} from "./projection";

const PINHOLE: CameraInfo = { width: 1280, height: 720, K: [500, 0, 640, 0, 500, 360, 0, 0, 1], D: [0, 0, 0, 0, 0] };
const LEVEL = { quiet: false, y: 0, yaw: 0, pitch: 0, roll: 0 };
const FRONT: CameraSpec = { id: "front", role: "front", ...LEVEL, x: 0.22, z: 0.09 };
const BACK: CameraSpec = { id: "back", role: "back", ...LEVEL, x: -0.14, z: 0.09, yaw: Math.PI };
// A real Kachaka front camera: intrinsics and mounting as the robot reports them (2026-11-08).
const KACHAKA_FRONT: CameraInfo = {
  width: 1280, height: 720,
  K: [509.37, 0, 651.07, 0, 504.42, 383.03, 0, 0, 1],
  D: [-0.2742, 0.1006, 0.00083, -0.00049, -0.0196],
};
const KACHAKA_CAM: CameraSpec = {
  id: "front", role: "front", quiet: false, x: 0.20164, y: -0.000455, z: 0.074891, yaw: -0.008372, pitch: 0.03703, roll: 0.008464,
};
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
  it("puts points above the floor higher in the image", () => {
    expect(project(FRONT, PINHOLE, 1.5, 0, 0.2)![1]).toBeLessThan(project(FRONT, PINHOLE, 1.5, 0)![1]);
  });
  it("lets the rear camera see behind the robot", () => {
    expect(project(BACK, PINHOLE, -0.8, 0)![0]).toBeCloseTo(640);
    expect(project(BACK, PINHOLE, 0.5, 0)).toBeNull();
  });
  it("raises the floor in the image when the camera tilts down, and shifts it when the camera turns", () => {
    const down = project({ ...FRONT, pitch: 0.04 }, PINHOLE, 3, 0)!;
    expect(down[1]).toBeLessThan(project(FRONT, PINHOLE, 3, 0)![1] - 15);
    expect(project({ ...FRONT, yaw: 0.1 }, PINHOLE, 2, 0)![0]).toBeGreaterThan(640 + 40); // turned left: ahead is right
  });
  it("matches the robot's own calibration (pixels computed from its static TF)", () => {
    for (const [x, y, u, v] of [[1.5, 0.3, 530.82, 394.35], [0.6, -0.2, 883.74, 451.53], [3, 0, 646.68, 377.88]] as const) {
      const p = project(KACHAKA_CAM, KACHAKA_FRONT, x, y)!;
      expect(p[0]).toBeCloseTo(u, 0);
      expect(p[1]).toBeCloseTo(v, 0);
    }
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
  it("follows the physics when reversing: turning left swings the rear to the right", () => {
    // the drawn reverse path used to be mirrored against what the robot did
    const [x, y, th] = pathPoints(-0.1, 0.3, 0.5).at(-1)!;
    expect(x).toBeLessThan(0);
    expect(y).toBeLessThan(0);
    expect(th).toBeGreaterThan(0);
  });
});

describe("displayPath", () => {
  it("draws tight turns with a wider radius instead of curling them up", () => {
    // 0.1 m/s with 0.3 rad/s is a 33 cm radius; on a real robot the lines hooked back on themselves
    const path = displayPath(0.1, 0.3, 1.2);
    for (const [, , th] of path) expect(Math.abs(th)).toBeLessThanOrEqual(Math.PI / 4 + 1e-9);
    const [x, y] = path.at(-1)!;
    const radius = (x * x + y * y) / (2 * y); // circle through the start, tangent to straight ahead
    expect(radius).toBeGreaterThan(0.75); // 0.8 m, give or take the 2 cm steps
    expect(y).toBeGreaterThan(0); // still turning left
  });
  it("keeps gentle turns and straight driving as they are", () => {
    expect(displayPath(0.2, 0, 1).at(-1)![0]).toBeCloseTo(1, 1);
    expect(displayPath(0.2, 0.1, 1).at(-1)!).toEqual(pathPoints(0.2, 0.1, 1).at(-1)!);
  });
});

describe("stopIndex", () => {
  const straight = pathPoints(0.1, 0, 1.2);
  it("ends the path where the nose would come within 5 cm of a wall", () => {
    const wall: [number, number][] = Array.from({ length: 21 }, (_, i) => [FP.x1 + 0.6, -0.3 + i * 0.03]);
    const end = straight[stopIndex(straight, FP, false, wall, []) - 1]!;
    expect(end[0]).toBeGreaterThan(0.5);
    expect(end[0]).toBeLessThanOrEqual(0.56);
  });
  it("ends the path at a keep-out zone", () => {
    const zone: [number, number][] = [[1.0, -1], [2, -1], [2, 1], [1.0, 1], [1.0, -1]];
    const end = straight[stopIndex(straight, FP, false, [], [densify(zone)]) - 1]!;
    expect(end[0] + FP.x1).toBeLessThan(1.0);
    expect(end[0] + FP.x1).toBeGreaterThan(0.9);
  });
  it("runs to the end when nothing is in the way", () => {
    expect(stopIndex(straight, FP, false, [[0, 2]], [])).toBe(straight.length);
  });
  it("knows inside from outside", () => {
    const square: [number, number][] = [[0, 0], [1, 0], [1, 1], [0, 1]];
    expect(inside(square, [0.5, 0.5])).toBe(true);
    expect(inside(square, [1.5, 0.5])).toBe(false);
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


describe("unproject", () => {
  it("finds the floor point a pixel shows, through lens distortion, front and back", () => {
    for (const [cam, info] of [[FRONT, PINHOLE], [KACHAKA_CAM, KACHAKA_FRONT], [BACK, PINHOLE]] as const) {
      const ahead = cam.role === "front" ? 1 : -1;
      for (const [x, y] of [[0.8, 0], [1.5, 0.4], [3, -1], [0.6, 0.25]] as const) {
        const px = project(cam, info, ahead * x, y)!;
        const back = unproject(cam, info, px[0], px[1])!;
        expect(back[0]).toBeCloseTo(ahead * x, 2);
        expect(back[1]).toBeCloseTo(y, 2);
      }
    }
  });
  it("refuses pixels above the horizon and points too far away", () => {
    expect(unproject(FRONT, PINHOLE, 640, 300)).toBeNull();
    const far = project(FRONT, PINHOLE, 20, 0)!;
    expect(unproject(FRONT, PINHOLE, far[0], far[1])).toBeNull();
  });
});

describe("frames and polylines", () => {
  it("converts between the map and the robot", () => {
    const pose: [number, number, number] = [2, 1, Math.PI / 2];
    const r = toRobotFrame(pose, [2, 3]);
    expect(r[0]).toBeCloseTo(2);
    expect(r[1]).toBeCloseTo(0);
    const m = toMapFrame(pose, r);
    expect(m[0]).toBeCloseTo(2);
    expect(m[1]).toBeCloseTo(3);
  });
  it("densifies a polyline without repeating corners", () => {
    const d = densify([[0, 0], [0.1, 0], [0.1, 0.1]], 0.05);
    expect(d).toHaveLength(5);
    expect(d[2]).toEqual([0.1, 0]);
  });
});

describe("uncoverTransform", () => {
  it("undoes coverTransform, also mirrored", () => {
    for (const mirrored of [false, true]) {
      const there = coverTransform(PINHOLE, 1440, 900, mirrored)([300, 500]);
      const back = uncoverTransform(PINHOLE, 1440, 900, mirrored)(there);
      expect(back[0]).toBeCloseTo(300);
      expect(back[1]).toBeCloseTo(500);
    }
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

describe("a rational_polynomial lens (eight coefficients)", () => {
  // the simulated Nova Carter's front camera, as its camera_info says, at the size it is streamed
  const SIM: CameraInfo = {
    width: 640, height: 360, K: [319.27, 0, 320, 0, 319.27, 180, 0, 0, 1],
    D: [0.14781, -0.032313, -0.000194, -0.000035, 0.008823, 0.517913, -0.06708, 0.01695],
  };
  it("pulls the edges in, and unproject() undoes project()", () => {
    const edge = project(FRONT, SIM, FRONT.x + 1.0, 0.9)!; // well off to the left
    const pinhole = project(FRONT, { ...SIM, D: [] }, FRONT.x + 1.0, 0.9)!;
    expect(Math.abs(edge[0] - 320)).toBeLessThan(Math.abs(pinhole[0] - 320)); // barrel: nearer the centre
    const back = unproject(FRONT, SIM, edge[0], edge[1])!;
    expect(back[0]).toBeCloseTo(FRONT.x + 1.0, 3);
    expect(back[1]).toBeCloseTo(0.9, 3);
  });
});

describe("occluder", () => {
  // a cabinet 1 m in front of the camera, 60 cm wide, sampled about as densely as a Kachaka's lidar
  const cabinet: [number, number][] = [];
  for (let y = -0.3; y <= 0.3; y += 0.017) cabinet.push([FRONT.x + 1.0, y]);
  const hidden = occluder(cabinet, FRONT);
  it("hides floor behind an obstacle and keeps the floor in front of it", () => {
    expect(hidden([FRONT.x + 1.5, 0])).toBe(true);
    expect(hidden([FRONT.x + 0.9, 0.1])).toBe(false);
    expect(hidden([FRONT.x + 1.03, 0])).toBe(false); // the very foot of the cabinet stays painted
  });
  it("leaves directions with nothing in the way alone", () => {
    expect(hidden([FRONT.x + 1.5, 1.5])).toBe(false);
    expect(occluder([], FRONT)([FRONT.x + 3, 0])).toBe(false);
  });
  it("asks the map only where the lidar has nothing", () => {
    const everywhere = () => true;
    expect(occluder(cabinet, FRONT, 0.05, everywhere)([FRONT.x + 0.9, 0.1])).toBe(false); // the lidar sees there
    expect(occluder(cabinet, FRONT, 0.05, everywhere)([FRONT.x - 2, 0])).toBe(true);
  });
});

describe("walls on the map in the way", () => {
  // a 4 x 4 m map, 5 cm cells, with a cabinet (a wall of cells) across x = 2.5 m from y = 1 m to 3 m
  const n = 80, cells = new Uint8Array(n * n);
  const cell = (x: number, y: number) => (n - 1 - Math.floor(y / 0.05)) * n + Math.floor(x / 0.05);
  for (let y = 1.0; y < 3.0; y += 0.05) cells[cell(2.5, y)] = 1;
  const grid: Grid = { width: n, height: n, resolution: 0.05, origin_x: 0, origin_y: 0, cells };
  const facingAway = wallBetween(grid, [3.5, 2.0, 0], BACK); // its rear camera looks towards the cabinet
  it("hides what is behind a wall", () => {
    expect(facingAway(toRobotFrame([3.5, 2.0, 0], [1.5, 2.0]))).toBe(true);
    expect(facingAway(toRobotFrame([3.5, 2.0, 0], [3.0, 2.0]))).toBe(false); // in front of the cabinet
    expect(facingAway(toRobotFrame([3.5, 2.0, 0], [2.0, 0.2]))).toBe(false); // past its end
  });
  it("still shows a point against the wall, and knows nothing off the map", () => {
    expect(facingAway(toRobotFrame([3.5, 2.0, 0], [2.6, 2.0]))).toBe(false);
    expect(facingAway(toRobotFrame([3.5, 2.0, 0], [-1.0, 2.0]))).toBe(true); // the cabinet comes first
    expect(wallBetween(grid, [3.5, 0.5, 0], BACK)(toRobotFrame([3.5, 0.5, 0], [-1.0, 0.5]))).toBe(false);
  });
  it("reads the map the server sends", () => {
    const m = { map_id: "m", width: 2, height: 1, resolution: 0.05, origin_x: 0, origin_y: 0, image: "", occupancy: btoa("\x00\x01") };
    expect([...decodeGrid(m).cells]).toEqual([0, 1]);
  });
});
