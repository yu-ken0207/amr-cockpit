import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Vec2, Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot, useStatic } from "../../state/robot";
import { useZones } from "../../state/zones";
import { useToast } from "../../ui/Toast";
import { decodeGrid, type Route } from "./planner";
import type { PlannerRequest } from "./planner.worker";

export interface Target {
  x: number;
  y: number;
  name: string;
}

interface MapState {
  image: HTMLImageElement | null;
  zones: Zone[];
  addZone: (z: Omit<Zone, "id">) => void;
  clearZones: () => void;
  trail: Vec2[];
  clearTrail: () => void;
  pin: Vec2 | null;
  setPin: (p: Vec2 | null) => void;
  dest: string;
  setDest: (id: string) => void;
  nav: (Target & { leg?: number; legs?: number }) | null; // where the robot is driving to by itself
  preview: Target | null; // what the next Go would drive to
  route: Route | null;
  routeMissing: boolean;
  goDest: () => void;
  goPin: () => void;
  goHome: () => void;
}

const Ctx = createContext<MapState | null>(null);
const REPLAN_MS = 2000;
const ARRIVED_M = 0.5;

let worker: Worker | null = null;
let requestId = 0;
const pending = new Map<number, (r: Route | null) => void>();
function post(msg: PlannerRequest) {
  if (!worker) {
    worker = new Worker(new URL("./planner.worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (ev: MessageEvent<{ id: number; route: Route | null }>) => {
      pending.get(ev.data.id)?.(ev.data.route);
      pending.delete(ev.data.id);
    };
  }
  worker.postMessage(msg);
}

/**
 * Map state shared by the mini map, the full map and the navigation banner.
 * The route shown is the one the robot drives: the server follows it corner by corner.
 */
export function MapStateProvider({ children }: { children: ReactNode }) {
  const link = useLink();
  const toast = useToast();
  const { t } = useI18n();
  const caps = useCaps();
  const { state } = useRobot();
  const { map, locations } = useStatic();
  const { zones, add, clear } = useZones();
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [trail, setTrail] = useState<Vec2[]>([]);
  const [pin, setPin] = useState<Vec2 | null>(null);
  const [dest, setDest] = useState("");
  const [homing, setHoming] = useState<{ sentAt: number; started: boolean } | null>(null);
  const [route, setRoute] = useState<Route | null>(null);
  const [routeMissing, setRouteMissing] = useState(false);
  const pose = state?.pose ?? null;
  const command = state?.status?.command ?? null;
  const following = state?.route ?? null;

  useEffect(() => {
    if (!map) return;
    const img = new Image();
    img.onload = () => setImage(img);
    img.src = `data:image/png;base64,${map.image}`;
    post({ type: "grid", grid: decodeGrid(map) });
    setTrail([]);
  }, [map]);

  useEffect(() => {
    if (!pose) return;
    setTrail((tr) => {
      const last = tr[tr.length - 1];
      if (last && Math.hypot(pose[0] - last[0], pose[1] - last[1]) < 0.05) return tr;
      const next = [...tr, [pose[0], pose[1]] as Vec2];
      return next.length > 4000 ? next.slice(-4000) : next;
    });
  }, [pose]);

  const location = locations.find((l) => l.id === dest);
  const home = locations.find((l) => l.id === "home");
  const preview = useMemo<Target | null>(() => {
    if (pin) return { x: pin[0], y: pin[1], name: t("nav.pin") };
    if (location) return { x: location.x, y: location.y, name: location.name };
    return null;
  }, [pin, location, t]);

  const nav: MapState["nav"] = following
    ? { x: following.goal[0], y: following.goal[1], name: following.name, leg: following.leg, legs: following.legs }
    : homing && home ? { x: home.x, y: home.y, name: t("map.home.hint") } : null;

  // Clear the pin once the robot gets there.
  const wasFollowing = useRef(following);
  useEffect(() => {
    const prev = wasFollowing.current;
    wasFollowing.current = following;
    if (prev && !following && pin && pose && Math.hypot(pose[0] - pin[0], pose[1] - pin[1]) < ARRIVED_M) setPin(null);
  }, [following, pin, pose]);

  // Going home is the robot's own command: show it until the command ends.
  useEffect(() => {
    if (!homing) return;
    if (command && !homing.started) setHoming({ ...homing, started: true });
    else if (!command && (homing.started || Date.now() - homing.sentAt > 5000)) setHoming(null);
  }, [command, homing]);

  // Route from where the robot is now; again when the target or zones change, and every 2 s.
  const target = nav ?? preview;
  const lastPlan = useRef({ at: 0, key: "" });
  useEffect(() => {
    if (!target || !pose || !map || !caps) {
      setRoute(null);
      setRouteMissing(false);
      return;
    }
    const key = `${target.x},${target.y}|${JSON.stringify(zones)}|${map.map_id}`;
    const now = Date.now();
    if (key === lastPlan.current.key && now - lastPlan.current.at < REPLAN_MS) return;
    lastPlan.current = { at: now, key };
    const inflate = Math.max(Math.abs(caps.footprint.y0), Math.abs(caps.footprint.y1)) + 0.05;
    const id = ++requestId;
    pending.set(id, (r) => {
      if (id !== requestId) return;
      setRoute(r);
      setRouteMissing(!r);
    });
    post({ type: "plan", id, zones, inflate, start: [pose[0], pose[1]], goal: [target.x, target.y] });
  }, [target, pose, zones, map, caps]);

  const value: MapState = {
    image, zones,
    addZone: (z) => { void add(z).then((ok) => toast(t(ok ? "toast.zoneAdded" : "toast.zoneSaveFailed"), !ok)); },
    clearZones: () => { void clear().then((ok) => toast(t(ok ? "toast.zonesCleared" : "toast.zoneSaveFailed"), !ok)); },
    trail, clearTrail: () => { setTrail([]); toast(t("toast.trailCleared")); },
    pin, setPin: (p) => { setPin(p); if (p) setDest(""); },
    dest, setDest: (id) => { setDest(id); if (id) setPin(null); },
    nav, preview, route, routeMissing,
    goDest: () => {
      if (!location) { toast(t("toast.chooseFirst")); return; }
      const sent = route
        ? link.act({ t: "goto_route", points: route.points, yaw: null, location: location.id, name: location.name })
        : link.act({ t: "goto", id: location.id }); // no map to plan on: let the robot find its way
      toast(sent ? t("toast.goTo", { name: location.name }) : t("toast.someoneElse"), !sent);
    },
    goPin: () => {
      if (!pin || !route) return;
      const sent = link.act({ t: "goto_route", points: route.points, yaw: null, location: null, name: t("nav.pin") });
      toast(sent ? t("toast.goTo", { name: t("nav.pin") }) : t("toast.someoneElse"), !sent);
    },
    goHome: () => {
      if (!link.act({ t: "home" })) { toast(t("toast.someoneElse"), true); return; }
      setHoming({ sentAt: Date.now(), started: false });
      toast(t("toast.home"));
    },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useMapState(): MapState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useMapState needs MapStateProvider");
  return v;
}

/** "12.4 m · about 45 s" for a route. */
export function useRouteSummary(): (r: Route) => string {
  const { t } = useI18n();
  const caps = useCaps();
  return (r) => {
    const sec = r.length / (caps?.nav_speed || 0.3);
    const time = sec < 90 ? t("route.seconds", { n: Math.max(5, Math.round(sec / 5) * 5) }) : t("route.minutes", { n: Math.round(sec / 60) });
    return t("route.summary", { distance: r.length.toFixed(1), time });
  };
}
