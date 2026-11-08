/// <reference lib="webworker" />
// Route planning off the main thread. The blocked grid is rebuilt only when the map, zones or size change.
// Plan with extra room first so corners stay clear of walls (robots refuse goals that hug them);
// fall back to the bare minimum for narrow doors.
import type { Vec2, Zone } from "../../api/protocol";
import { buildBlocked, planRoute, type Blocked, type OccGrid } from "./planner";

export type PlannerRequest =
  | { type: "grid"; grid: OccGrid }
  | { type: "plan"; id: number; zones: Zone[]; inflate: number; start: Vec2; goal: Vec2 };

const EXTRA_ROOM = 0.12; // m

let grid: OccGrid | null = null;
let cache = new Map<string, Blocked>();

function blockedFor(g: OccGrid, zones: Zone[], inflate: number): Blocked {
  const key = `${inflate}|${JSON.stringify(zones)}`;
  let b = cache.get(key);
  if (!b) {
    if (cache.size > 6) cache = new Map();
    b = buildBlocked(g, zones, inflate);
    cache.set(key, b);
  }
  return b;
}

self.onmessage = (ev: MessageEvent<PlannerRequest>) => {
  const msg = ev.data;
  if (msg.type === "grid") {
    grid = msg.grid;
    cache = new Map();
    return;
  }
  if (!grid) {
    self.postMessage({ id: msg.id, route: null });
    return;
  }
  const route = planRoute(blockedFor(grid, msg.zones, msg.inflate + EXTRA_ROOM), msg.start, msg.goal)
    ?? planRoute(blockedFor(grid, msg.zones, msg.inflate), msg.start, msg.goal);
  self.postMessage({ id: msg.id, route });
};
