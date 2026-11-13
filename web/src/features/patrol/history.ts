import type { PatrolRun, PatrolRunStop } from "../../api/protocol";

const NEAR_M = 3; // a change this close to a stop belongs to it

export interface Cell {
  run: PatrolRun;
  stop: PatrolRunStop | undefined;
  photo: string | null;
  verdict: { abnormal: boolean; unclear: boolean; note: string; event: string | null } | null;
  changes: number;
}

/** What a run says about one stop: its photo, the agent's last verdict, and the changes found near it that nobody
 *  marked normal. */
export function cellOf(run: PatrolRun, stopId: string): Cell {
  const stop = run.stops.find((s) => s.id === stopId);
  const notes = (run.annotations ?? []).filter((a) => a.target === stopId);
  const last = notes[notes.length - 1];
  const changes = stop ? (run.changes ?? []).filter((c) => !c.normal && Math.hypot(c.x - stop.x, c.y - stop.y) <= NEAR_M).length : 0;
  return {
    run, stop, photo: stop?.photos?.[0] ?? null, changes,
    verdict: last ? { abnormal: last.verdict === "abnormal", unclear: last.verdict === "unclear", note: last.note ?? "",
      event: last.event ?? null } : null,
  };
}
