import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/rest";
import type { PatrolRoute, PatrolRun } from "../../api/protocol";
import { useRobot } from "../../state/robot";

interface PatrolData {
  routes: PatrolRoute[];
  runs: PatrolRun[];
  reload: () => void;
  save: (r: PatrolRoute) => Promise<PatrolRoute | null>;
  remove: (id: string) => Promise<boolean>;
  /** A run ended with a stop not reached (or was stopped) since the records were last looked at. */
  unseen: boolean;
  markSeen: () => void;
}

const Ctx = createContext<PatrolData | null>(null);
const SEEN_KEY = "amr_cockpit_patrol_seen";

// stops not reached, a run that was stopped, skipped or missed, a robot left away from its dock, or a finding
const needsLook = (r: PatrolRun) => r.outcome !== "running" &&
  (r.outcome !== "completed" || !r.docked || r.findings.some((f) => f.stage === "finding" && !f.normal));

/** Patrol routes and run records from the server, reloaded when a run ends. */
export function PatrolProvider({ children }: { children: ReactNode }) {
  const { state } = useRobot();
  const [routes, setRoutes] = useState<PatrolRoute[]>([]);
  const [runs, setRuns] = useState<PatrolRun[]>([]);
  const [seen, setSeen] = useState<string>(() => {
    try { return localStorage.getItem(SEEN_KEY) ?? ""; } catch { return ""; }
  });

  const reload = useCallback(() => {
    void api.patrolRoutes().then((r) => r && setRoutes(r));
    void api.patrolRuns().then((r) => r && setRuns(r));
  }, []);
  useEffect(reload, [reload]);

  // a run started or ended, or zones or saved places changed: records and whether routes still hold changed
  const key = `${state?.patrol?.run ?? ""}|${state?.zones_rev ?? 0}|${state?.places_rev ?? 0}`;
  const was = useRef(key);
  useEffect(() => {
    if (was.current !== key) reload();
    was.current = key;
  }, [key, reload]);

  const save = useCallback(async (r: PatrolRoute) => {
    const saved = await api.savePatrolRoute(r);
    if (saved) setRoutes((rs) => [...rs.filter((x) => x.id !== saved.id), saved].sort((a, b) => a.id.localeCompare(b.id)));
    return saved;
  }, []);
  const remove = useCallback(async (id: string) => {
    const ok = !!(await api.deletePatrolRoute(id));
    if (ok) setRoutes((rs) => rs.filter((x) => x.id !== id));
    return ok;
  }, []);

  const latestProblem = runs.find(needsLook)?.id ?? "";
  const unseen = latestProblem > seen;
  const markSeen = useCallback(() => {
    const newest = runs[0]?.id ?? "";
    setSeen(newest);
    try { localStorage.setItem(SEEN_KEY, newest); } catch { /* storage blocked */ }
  }, [runs]);

  const value = useMemo(() => ({ routes, runs, reload, save, remove, unseen, markSeen }),
    [routes, runs, reload, save, remove, unseen, markSeen]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function usePatrol(): PatrolData {
  const v = useContext(Ctx);
  if (!v) throw new Error("usePatrol needs PatrolProvider");
  return v;
}

/** Short random id that works without a secure context (crypto.randomUUID needs https). */
export function newId(prefix: string): string {
  return `${prefix}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
}
