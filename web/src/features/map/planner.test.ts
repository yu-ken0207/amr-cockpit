import { describe, expect, it } from "vitest";
import { buildBlocked, planRoute, type OccGrid } from "./planner";

/** 10 m x 6 m room at 0.05 m with a wall at x = 5 m that has a door between y = 4 and 5 m. */
function room(): OccGrid {
  const width = 200, height = 120, res = 0.05;
  const cells = new Uint8Array(width * height);
  for (let r = 0; r < height; r++) {
    for (let c = 0; c < width; c++) {
      const x = c * res, y = (height - r) * res;
      const border = r === 0 || r === height - 1 || c === 0 || c === width - 1;
      const wall = x >= 5 && x < 5.1 && !(y > 4 && y < 5);
      if (border || wall) cells[r * width + c] = 1;
    }
  }
  return { width, height, resolution: res, origin_x: 0, origin_y: 0, cells };
}

describe("planRoute", () => {
  it("goes through the door", () => {
    const b = buildBlocked(room(), [], 0.2);
    const route = planRoute(b, [2, 1], [8, 1])!;
    expect(route).not.toBeNull();
    const atWall = route.points.filter(([x]) => x > 4.5 && x < 5.6);
    expect(atWall.some(([, y]) => y > 4 && y < 5)).toBe(true);
    expect(route.length).toBeGreaterThan(8.5); // straight across would be 6 m
  });
  it("is a straight line in the open", () => {
    const route = planRoute(buildBlocked(room(), [], 0.2), [1, 1], [4, 3])!;
    expect(route.points).toHaveLength(2);
    expect(route.length).toBeCloseTo(Math.hypot(3, 2), 5);
  });
  it("goes around a keep-out zone", () => {
    const zone = { id: "z", x1: 2, y1: 0, x2: 2.5, y2: 4.5 };
    const route = planRoute(buildBlocked(room(), [zone], 0.2), [1, 1], [4, 1])!;
    expect(Math.max(...route.points.map(([, y]) => y))).toBeGreaterThan(4.5);
  });
  it("refuses a goal in a wall or a zone", () => {
    const b = buildBlocked(room(), [{ id: "z", x1: 7, y1: 2, x2: 9, y2: 3 }], 0.2);
    expect(planRoute(b, [2, 1], [5.05, 2])).toBeNull();
    expect(planRoute(b, [2, 1], [8, 2.5])).toBeNull();
  });
  it("can leave a start that is too close to a wall", () => {
    const route = planRoute(buildBlocked(room(), [], 0.2), [0.12, 1], [3, 1]);
    expect(route).not.toBeNull();
  });
});
