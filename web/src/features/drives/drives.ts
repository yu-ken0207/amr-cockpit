import type { DriveEvent, DriveFrame, DriveSample } from "../../api/protocol";

/** The sample in force at time t: the last one at or before it (the first one before the drive began). */
export function sampleAt(samples: DriveSample[], t: number): DriveSample | null {
  if (!samples.length) return null;
  let lo = 0, hi = samples.length - 1;
  if (t <= samples[0]!.t) return samples[0]!;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (samples[mid]!.t <= t) lo = mid; else hi = mid - 1;
  }
  return samples[lo]!;
}

/** One camera's frame shown at time t: the last one taken at or before it, if one was taken within `fresh` s. */
export function frameAt(frames: DriveFrame[], camera: string, t: number, fresh = 2): DriveFrame | null {
  let best: DriveFrame | null = null;
  for (const f of frames) {
    if (f.camera !== camera) continue;
    if (f.t > t) break;
    best = f;
  }
  return best && t - best.t <= fresh ? best : null;
}

export interface Span { from: number; to: number; note: string | null }

/** The stretches in which the safety limits held the robot back (scale below 1, or a reason given). */
export function heldSpans(samples: DriveSample[]): Span[] {
  const out: Span[] = [];
  let open: Span | null = null;
  for (const s of samples) {
    const held = !s.estop && (s.note != null || (s.scale ?? 1) < 1); // the emergency stop has marks of its own
    if (held && !open) open = { from: s.t, to: s.t, note: s.note ?? null };
    else if (held && open) { open.to = s.t; open.note ??= s.note ?? null; }
    else if (!held && open) { out.push(open); open = null; }
  }
  if (open) out.push(open);
  return out;
}

/** The path driven, as map points. */
export const pathOf = (samples: DriveSample[]): [number, number][] =>
  samples.flatMap((s) => (s.pose ? [[s.pose[0], s.pose[1]] as [number, number]] : []));

/** Where the robot was at time t, between the samples around it. */
export function poseAt(samples: DriveSample[], t: number): [number, number, number] | null {
  const a = sampleAt(samples, t);
  if (!a?.pose) return null;
  const i = samples.indexOf(a), b = samples[i + 1];
  if (!b?.pose || b.t <= a.t || t <= a.t) return [...a.pose];
  const k = Math.min(1, (t - a.t) / (b.t - a.t));
  const turn = Math.atan2(Math.sin(b.pose[2] - a.pose[2]), Math.cos(b.pose[2] - a.pose[2]));
  return [a.pose[0] + (b.pose[0] - a.pose[0]) * k, a.pose[1] + (b.pose[1] - a.pose[1]) * k, a.pose[2] + turn * k];
}

/** The keys held, as arrows. */
export const arrows = (keys: string | undefined) =>
  [["u", "↑"], ["d", "↓"], ["l", "←"], ["r", "→"]].filter(([k]) => keys?.includes(k!)).map(([, a]) => a).join(" ");

/** Events that matter most first on the timeline: the emergency stop, then failures, then the rest. */
export const eventTone = (e: DriveEvent): "stop" | "bad" | "plain" =>
  e.kind === "estop" ? "stop" : !e.ok ? "bad" : "plain";

/** Seconds as m:ss. */
export const mss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** Where to look on the map: the middle of the path, and how much closer than the whole map (1 = all of it). */
export function pathView(path: [number, number][], mapW: number, mapH: number, room = 3): { center: [number, number]; scale: number } | null {
  if (!path.length) return null;
  const xs = path.map((p) => p[0]), ys = path.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const scale = Math.min(mapW / (x1 - x0 + 2 * room), mapH / (y1 - y0 + 2 * room));
  return { center: [(x0 + x1) / 2, (y0 + y1) / 2], scale: Math.max(1, Math.min(8, scale)) };
}
