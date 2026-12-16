/** First-drive tips (docs/features.md, Getting started): a three-step tour the first time, then a line at the moment
 *  each thing is needed, until it has been done. Remembered per browser. */
export type TipId = "depart" | "drive" | "stop";
export interface TipsSaved { tour: boolean; done: TipId[]; off: boolean }
export const NONE_SAVED: TipsSaved = { tour: false, done: [], off: false };
const KEY = "amr_cockpit_tips";

export interface TipContext {
  mayRun: boolean; // this page may drive at all
  canAct: boolean; // ...and nobody else has control
  hasDock: boolean;
  charging: boolean; // on the dock
  estop: boolean;
  moving: boolean; // the robot is being sent a speed
  busy: boolean; // a patrol, the sentry, the guard, a route: not the moment for driving tips
}

/** The tour's steps for this robot: leaving the dock only when it has one. */
export function tourSteps(hasDock: boolean): TipId[] {
  return hasDock ? ["depart", "drive", "stop"] : ["drive", "stop"];
}

export const showTour = (s: TipsSaved, c: TipContext) => !s.tour && !s.off && c.mayRun;

/** The tip for now, if any: one thing at a time, in the order a first drive needs them. */
export function tipNow(s: TipsSaved, c: TipContext): TipId | null {
  if (s.off || !s.tour || !c.mayRun || !c.canAct || c.estop || c.busy) return null;
  const todo = (id: TipId) => !s.done.includes(id);
  if (c.hasDock && c.charging) return todo("depart") ? "depart" : null;
  if (todo("drive")) return "drive";
  if (todo("stop") && s.done.includes("drive")) return "stop";
  return null;
}

export function loadTips(): TipsSaved {
  try {
    const got = JSON.parse(localStorage.getItem(KEY) ?? "null") as Partial<TipsSaved> | null;
    return got ? { ...NONE_SAVED, ...got, done: Array.isArray(got.done) ? got.done : [] } : NONE_SAVED;
  } catch {
    return NONE_SAVED;
  }
}

const listeners = new Set<() => void>();
let current: TipsSaved | null = null;

export function tipsSaved(): TipsSaved {
  current ??= loadTips();
  return current;
}

export function saveTips(next: TipsSaved): void {
  current = next;
  try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* storage blocked: for this visit only */ }
  listeners.forEach((f) => f());
}

export function onTips(f: () => void): () => void {
  listeners.add(f);
  return () => { listeners.delete(f); };
}

export const markDone = (s: TipsSaved, id: TipId): TipsSaved => (s.done.includes(id) ? s : { ...s, done: [...s.done, id] });
