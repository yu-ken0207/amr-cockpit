import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/rest";
import type { PatrolRoute, PatrolRun } from "../../api/protocol";
import { useRobot } from "../../state/robot";
import { lookAt } from "./logic";

interface PatrolData {
  routes: PatrolRoute[];
  runs: PatrolRun[];
  reload: () => void;
  save: (r: PatrolRoute) => Promise<PatrolRoute | null>;
  remove: (id: string) => Promise<boolean>;
  /** Something needs a look (see lookAt) since the records were last opened. */
  unseen: boolean;
  markSeen: () => void;
}

const Ctx = createContext<PatrolData | null>(null);
const SEEN_KEY = "amr_cockpit_patrol_seen_at";

/** Patrol routes and run records from the server, reloaded when a run ends. */
export function PatrolProvider({ children }: { children: ReactNode }) {
  const { state } = useRobot();
  const [routes, setRoutes] = useState<PatrolRoute[]>([]);
  const [runs, setRuns] = useState<PatrolRun[]>([]);
  const [seen, setSeen] = useState<number>(() => {
    try { return Number(localStorage.getItem(SEEN_KEY)) || 0; } catch { return 0; }
  });

  const reload = useCallback(() => {
    void api.patrolRoutes().then((r) => r && setRoutes(r));
    void api.patrolRuns().then((r) => r && setRuns(r));
  }, []);
  useEffect(reload, [reload]);

  // a run started or ended, a record changed (an agent's verdict, "this is normal"), or zones or saved places
  // changed: records and whether routes still hold changed
  const key = `${state?.patrol?.run ?? ""}|${state?.records_rev ?? 0}|${state?.zones_rev ?? 0}|${state?.places_rev ?? 0}`;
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

  const latest = Math.max(0, ...runs.map(lookAt));
  const unseen = latest > seen;
  const markSeen = useCallback(() => {
    setSeen(latest);
    try { localStorage.setItem(SEEN_KEY, String(latest)); } catch { /* storage blocked */ }
  }, [latest]);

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
