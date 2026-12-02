import type { Vec2, Zone } from "../../api/protocol";
import type { MapView } from "./mapView";

/** A grip on a selected zone: an edge (n, s, e, w: the top, bottom, right, left one on a north-up map) or a corner. */
export type Grip = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";

export const GRIP_PX = 14; // how close the pointer must be to a grip (CSS pixels): about a fingertip
export const MIN_ZONE_M = 0.1; // the smallest side a zone keeps while it is being resized

/** x1 < x2 and y1 < y2, as the server keeps them. Drawn zones can come either way round. */
export function normalized<T extends Zone>(z: T): T {
  return { ...z, x1: Math.min(z.x1, z.x2), y1: Math.min(z.y1, z.y2), x2: Math.max(z.x1, z.x2), y2: Math.max(z.y1, z.y2) };
}

/** The zone under a map point; where zones overlap, the one drawn last (on top). */
export function zoneAt(zones: Zone[], p: Vec2): Zone | null {
  for (let i = zones.length - 1; i >= 0; i--) {
    const z = normalized(zones[i]!);
    if (p[0] >= z.x1 && p[0] <= z.x2 && p[1] >= z.y1 && p[1] <= z.y2) return zones[i]!;
  }
  return null;
}

/** Where each grip sits, in map coordinates. Corners first, so a corner wins over the edges next to it. */
export function grips(zone: Zone): [Grip, Vec2][] {
  const z = normalized(zone), mx = (z.x1 + z.x2) / 2, my = (z.y1 + z.y2) / 2;
  return [
    ["ne", [z.x2, z.y2]], ["nw", [z.x1, z.y2]], ["se", [z.x2, z.y1]], ["sw", [z.x1, z.y1]],
    ["n", [mx, z.y2]], ["s", [mx, z.y1]], ["e", [z.x2, my]], ["w", [z.x1, my]],
  ];
}

/** The grip of `zone` nearest to canvas pixel `px`, within `radius` canvas pixels. */
export function gripAt(zone: Zone, view: MapView, px: Vec2, radius: number): { grip: Grip; at: Vec2 } | null {
  let best: { grip: Grip; at: Vec2 } | null = null, bestD = radius;
  for (const [grip, at] of grips(zone)) {
    const [cx, cy] = view.toCanvas(at[0], at[1]);
    const d = Math.hypot(cx - px[0], cy - px[1]);
    if (d <= bestD) { best = { grip, at }; bestD = d; }
  }
  return best;
}

/** `zone` with the edges a grip holds moved to `p`. It never turns inside out: each side keeps MIN_ZONE_M. */
export function resized<T extends Zone>(zone: T, grip: Grip, p: Vec2): T {
  const z = normalized(zone);
  if (grip.includes("n")) z.y2 = Math.max(p[1], z.y1 + MIN_ZONE_M);
  if (grip.includes("s")) z.y1 = Math.min(p[1], z.y2 - MIN_ZONE_M);
  if (grip.includes("e")) z.x2 = Math.max(p[0], z.x1 + MIN_ZONE_M);
  if (grip.includes("w")) z.x1 = Math.min(p[0], z.x2 - MIN_ZONE_M);
  return z;
}

/** The resize cursor for a grip on a map turned by `rot` (rad, counter-clockwise; 0 is north up). */
export function gripCursor(grip: Grip, rot = 0): string {
  const dir: Record<Grip, number> = { e: 0, ne: 45, n: 90, nw: 135, w: 180, sw: 225, s: 270, se: 315 };
  const a = ((((dir[grip] + (rot * 180) / Math.PI) % 180) + 180) % 180); // a resize cursor points both ways
  const k = Math.round(a / 45) % 4;
  return ["ew-resize", "nesw-resize", "ns-resize", "nwse-resize"][k]!;
}

/** "2.4 × 1.1 m": a zone's size for its label. */
export function sizeText(zone: Zone): string {
  const z = normalized(zone);
  return `${(z.x2 - z.x1).toFixed(1)} × ${(z.y2 - z.y1).toFixed(1)} m`;
}

/** Same rectangle, to the centimetre (what the server's route check rounds to). */
export function sameZone(a: Zone, b: Zone): boolean {
  const p = normalized(a), q = normalized(b), r = (v: number) => Math.round(v * 100);
  return r(p.x1) === r(q.x1) && r(p.y1) === r(q.y1) && r(p.x2) === r(q.x2) && r(p.y2) === r(q.y2);
}
