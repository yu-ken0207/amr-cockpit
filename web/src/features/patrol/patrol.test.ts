import { describe, expect, it } from "vitest";
import type { PatrolRoute } from "../../api/protocol";
import { dirKey, routeStatus } from "./logic";

const route = (over: Partial<PatrolRoute>): PatrolRoute => ({
  id: "r", name: "n", map_id: "m", stops: [], trial: null, validated: false,
  options: { trail: true, people: true, obstacles: true, light: true },
  schedule: { enabled: false, times: [], days: [0, 1, 2, 3, 4], skip: [] }, ...over,
});

describe("patrol routes", () => {
  it("names headings by compass point (map frame: 0 is east, counter-clockwise)", () => {
    expect(dirKey(0)).toBe("dir.0");
    expect(dirKey(Math.PI / 2)).toBe("dir.2");
    expect(dirKey(-Math.PI / 2)).toBe("dir.6");
    expect(dirKey(Math.PI)).toBe("dir.4");
    expect(dirKey(-Math.PI)).toBe("dir.4");
  });
  it("says what a route needs before it can run on a schedule", () => {
    expect(routeStatus(route({})).key).toBe("patrol.status.needsTrial");
    expect(routeStatus(route({ trial: { run: "x", at: 0, geometry: "g" } })).key).toBe("patrol.status.stale");
    expect(routeStatus(route({ validated: true })).key).toBe("patrol.status.ready");
    expect(routeStatus(route({ validated: true, schedule: { enabled: true, times: ["22:00"], days: [0], skip: [] } })).key)
      .toBe("patrol.status.scheduled");
  });
});
