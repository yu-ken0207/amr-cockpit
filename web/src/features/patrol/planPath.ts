import type { CaptureLeg, Vec2 } from "../../api/protocol";

/** A capture plan's legs, edited on the map (docs/capture-plans.md, Editing the path). Positions are map metres;
 * `nearest` works in any plane, so the page can hit-test in canvas pixels. */

export const JOIN_M = 0.3; // as capture.py: a leg starting this close to where the last one ended is driven straight on

export const newLeg = (points: Vec2[]): CaptureLeg => ({ points, speed: null, photograph: true, frame_hz: null, issue: null });

export function lengthOf(points: Vec2[]): number {
  let s = 0;
  for (let i = 1; i < points.length; i++) s += Math.hypot(points[i]![0] - points[i - 1]![0], points[i]![1] - points[i - 1]![1]);
  return s;
}

/** Where `p` is nearest a polyline: the segment (from point `seg` to `seg + 1`), that point, and how far. */
export function nearest(points: Vec2[], p: Vec2): { seg: number; at: Vec2; d: number } {
  let best = { seg: 0, at: points[0] ?? p, d: Infinity };
  for (let i = 1; i < points.length; i++) {
    const [ax, ay] = points[i - 1]!, [bx, by] = points[i]!;
    const dx = bx - ax, dy = by - ay, n2 = dx * dx + dy * dy;
    const u = n2 > 0 ? Math.min(1, Math.max(0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / n2)) : 0;
    const at: Vec2 = [ax + dx * u, ay + dy * u];
    const d = Math.hypot(at[0] - p[0], at[1] - p[1]);
    if (d < best.d) best = { seg: i - 1, at, d };
  }
  return best;
}

const withPoints = (leg: CaptureLeg, points: Vec2[]): CaptureLeg => ({ ...leg, points, issue: null });

/** `at` put in after point `seg`. */
export const insertPoint = (leg: CaptureLeg, seg: number, at: Vec2): CaptureLeg =>
  withPoints(leg, [...leg.points.slice(0, seg + 1), at, ...leg.points.slice(seg + 1)]);

export const movePoint = (leg: CaptureLeg, k: number, to: Vec2): CaptureLeg =>
  withPoints(leg, leg.points.map((q, i) => (i === k ? to : q)));

/** Without point k; null when fewer than two would be left. */
export const removePoint = (leg: CaptureLeg, k: number): CaptureLeg | null =>
  leg.points.length <= 2 ? null : withPoints(leg, leg.points.filter((_, i) => i !== k));

export const reverse = (leg: CaptureLeg): CaptureLeg => withPoints(leg, [...leg.points].reverse());

/** Leg `li` cut in two at its point k (an inner point), each keeping its settings. */
export function splitAt(legs: CaptureLeg[], li: number, k: number): CaptureLeg[] {
  const leg = legs[li];
  if (!leg || k <= 0 || k >= leg.points.length - 1) return legs;
  return [...legs.slice(0, li), withPoints(leg, leg.points.slice(0, k + 1)), withPoints(leg, leg.points.slice(k)),
    ...legs.slice(li + 1)];
}

/** Leg `li` one place earlier (-1) or later (+1) in the tour. */
export function shift(legs: CaptureLeg[], li: number, by: -1 | 1): CaptureLeg[] {
  const j = li + by;
  if (j < 0 || j >= legs.length) return legs;
  const out = [...legs];
  [out[li], out[j]] = [out[j]!, out[li]!];
  return out;
}

/** Where the robot finds its own way, between one leg's end and the next one's start. */
export function jumps(legs: CaptureLeg[]): Vec2[][] {
  const out: Vec2[][] = [];
  for (let i = 1; i < legs.length; i++) {
    const a = legs[i - 1]!.points.at(-1)!, b = legs[i]!.points[0]!;
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) > JOIN_M) out.push([a, b]);
  }
  return out;
}
