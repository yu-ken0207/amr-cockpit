import type { PatrolChange, PatrolRun, PatrolSeen } from "../../api/protocol";

/** Something marked in one of the two photos: shares of the photo, or its pixels (the lidar's). */
export interface Mark { on: "before" | "now"; name: string; box: [number, number, number, number]; pixels?: boolean }

/** A stop's photo, or a change's, beside the one of an earlier round. */
export interface Pair {
  before: { run: string; photo: string };
  now: { run: string; photo: string };
  marks: Mark[];
}

/** A box as CSS percentages of its photo; null when it is in pixels and the photo's size is not known yet. */
export function placed(m: Mark, size: { w: number; h: number } | null): { left: string; top: string; width: string; height: string } | null {
  if (m.pixels && !size) return null;
  const [w, h] = m.pixels ? [size!.w, size!.h] : [1, 1];
  const at = (v: number, of: number) => Math.min(1, Math.max(0, v / of));
  const [x0, y0, x1, y1] = [at(m.box[0], w), at(m.box[1], h), at(m.box[2], w), at(m.box[3], h)];
  const pct = (v: number) => `${(v * 100).toFixed(2)}%`;
  return { left: pct(x0), top: pct(y0), width: pct(x1 - x0), height: pct(y1 - y0) };
}

export function pairOfSeen(run: string, s: PatrolSeen, gone: (name: string) => string): Pair {
  return {
    before: { run: s.ref_run, photo: s.ref_photo }, now: { run, photo: s.photo },
    marks: s.things.map((x) => ({ on: x.what === "new" ? "now" : "before", name: x.what === "new" ? x.name : gone(x.name), box: x.box as Mark["box"] })),
  };
}

/** null: it has no photo of its own or none to stand beside it. */
export function pairOfChange(run: string, c: PatrolChange, name: string): Pair | null {
  if (!c.photo || !c.ref_run || !c.ref_photo) return null;
  const box = c.kind === "gone" ? c.ref_box : c.box;
  return {
    before: { run: c.ref_run, photo: c.ref_photo }, now: { run, photo: c.photo },
    marks: box ? [{ on: c.kind === "gone" ? "before" : "now", name, box: box as Mark["box"], pixels: true }] : [],
  };
}

/** The photos behind an incident about a stop or a change of a run. */
export function pairOfTarget(run: PatrolRun, target: string, change: (c: PatrolChange) => string, gone: (name: string) => string): Pair | null {
  const c = run.changes.find((x) => x.id === target);
  if (c) return pairOfChange(run.id, c, change(c));
  const seen = run.seen.filter((x) => x.stop === target && x.said !== "normal");
  const one = seen.find((x) => x.matters) ?? seen[0];
  return one ? pairOfSeen(run.id, one, gone) : null;
}

/** When a run began, out of its id (20261125-060003): 11/25 06:00. */
export function runTime(id: string): string {
  const m = /^\d{4}(\d\d)(\d\d)-(\d\d)(\d\d)/.exec(id);
  return m ? `${Number(m[1])}/${Number(m[2])} ${m[3]}:${m[4]}` : "";
}
