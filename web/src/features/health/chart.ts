import type { HealthPoint } from "../../api/protocol";

/** Where a time lands across a plot `width` wide spanning [since, until]. */
export const xOf = (t: number, since: number, until: number, width: number) =>
  until > since ? ((t - since) / (until - since)) * width : 0;

/**
 * The battery line as an SVG path, broken where readings are missing (the robot out of reach, the cockpit off):
 * points more than two steps apart are not joined.
 */
export function batteryPath(points: HealthPoint[], since: number, until: number, step: number, width: number,
                            height: number): string {
  let d = "", last: number | null = null;
  for (const p of points) {
    if (p.battery == null) { last = null; continue; }
    const x = xOf(p.t + step / 2, since, until, width), y = height - (p.battery / 100) * height;
    d += `${last != null && p.t - last <= 2 * step ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    last = p.t;
  }
  return d;
}

/** Runs of steps where a share (charging, up, ...) holds for at least half the step: [x0, x1] across the plot. */
export function runs(points: HealthPoint[], holds: (p: HealthPoint) => boolean, since: number, until: number,
                     step: number, width: number): [number, number][] {
  const out: [number, number][] = [];
  let start: number | null = null, end = 0;
  for (const p of points) {
    if (holds(p) && start != null && p.t <= end + step / 2) { end = p.t + step; continue; }
    if (start != null) out.push([xOf(start, since, until, width), xOf(end, since, until, width)]);
    start = holds(p) ? p.t : null;
    end = p.t + step;
  }
  if (start != null) out.push([xOf(start, since, until, width), xOf(end, since, until, width)]);
  return out;
}

/** Evenly spaced round times to label an axis spanning [since, until] (local time), about `count` of them. */
export function ticks(since: number, until: number, count = 6): number[] {
  const span = until - since;
  const steps = [3600, 3 * 3600, 6 * 3600, 12 * 3600, 86400, 2 * 86400, 7 * 86400];
  const every = steps.find((s) => span / s <= count) ?? steps[steps.length - 1]!;
  const offset = new Date(since * 1000).getTimezoneOffset() * 60; // round in local time
  const first = Math.ceil((since - offset) / every) * every + offset;
  const out: number[] = [];
  for (let t = first; t <= until; t += every) out.push(t);
  return out;
}
