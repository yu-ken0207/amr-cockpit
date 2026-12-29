import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/rest";
import type { DryRunRequest, KeepOut, Location, NoteCode, Rect, RoutePlan, Vec2 } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot, useStatic } from "../../state/robot";
import type { MapView } from "./mapView";
import { gripOf, placeAt } from "./places";
import { useZones } from "../../state/zones";
import { useToast } from "../../ui/Toast";

export type Route = RoutePlan;

export interface Target {
  x: number;
  y: number;
  name: string;
}

interface MapState {
  image: HTMLImageElement | null;
  zones: KeepOut[];
  addZone: (z: Rect) => void;
  updateZone: (z: KeepOut) => void;
  removeZone: (id: string) => void;
  clearZones: () => void;
  trail: Vec2[];
  clearTrail: () => void;
  pin: Vec2 | null;
  setPin: (p: Vec2 | null) => void;
  dest: string;
  setDest: (id: string) => void;
  place: string | null; // the saved place tapped on the map, to go to or change
  setPlace: (id: string | null) => void;
  editing: boolean; // that place can be dragged on the map, and turned by its arrow
  setEditing: (on: boolean) => void;
  draft: Location | null;
  tapPlace: (view: MapView | null, p: Vec2) => boolean; // whether the tap was for a saved place
  facePlace: (yaw: number) => void;
  grabPlace: (view: MapView, p: Vec2) => boolean; // a press: whether it took hold of the place being changed
  dragPlace: (p: Vec2) => boolean;
  dropPlace: (moved: boolean) => boolean;
  nav: (Target & { leg?: number; legs?: number; home?: boolean }) | null; // where the robot is driving to by itself
  preview: Target | null; // what the next Go would drive to
  route: Route | null;
  routeMissing: boolean;
  goDest: () => void;
  goPin: () => void;
  goHome: () => void;
  canDry: boolean; // the twin is set up here: movements can be tried on it first (dry_run.py)
  dry: boolean; // Go, Go here and Home try it on the twin first
  setDry: (on: boolean) => void;
}

const DRY_KEY = "cockpit.dryFirst";

function storedDry(): boolean {
  try { return localStorage.getItem(DRY_KEY) === "1"; } catch { return false; }
}

const Ctx = createContext<MapState | null>(null);
const REPLAN_MS = 2000;
const ARRIVED_M = 0.5;

function lengthOf(points: Vec2[]): number {
  let n = 0;
  for (let i = 1; i < points.length; i++) n += Math.hypot(points[i]![0] - points[i - 1]![0], points[i]![1] - points[i - 1]![1]);
  return n;
}

/**
 * Map state shared by the mini map, the full map and the navigation banner.
 * Routes come from the server, which plans around walls and keep-out zones and then drives them, so what is
 * shown before Go is what the robot will follow, and while it drives the drawing is the server's own route.
 */
export function MapStateProvider({ children }: { children: ReactNode }) {
  const link = useLink();
  const toast = useToast();
  const { t, note } = useI18n();
  const { state } = useRobot();
  const { map, locations, shelves } = useStatic();
  const { zones, add, update, remove, clear, set: setZones } = useZones();
  const [canDry, setCanDry] = useState(false);
  const [dry, setDryState] = useState(storedDry);
  useEffect(() => { void api.twinSync().then((s) => setCanDry(!!s?.configured)); }, []);
  const setDry = (on: boolean) => {
    setDryState(on);
    try { localStorage.setItem(DRY_KEY, on ? "1" : "0"); } catch { /* kept for this page only */ }
  };
  const tryFirst = (req: DryRunRequest) => {
    void api.dryRun(req).then((r) => {
      if (typeof r === "string") toast(t("dry.cannot", { why: note({ code: r as NoteCode, params: {} }) || r }), true);
      else toast(t("dry.started", { name: r.name || t("nav.pin") }));
    });
  };
  const dryFirst = canDry && dry;
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [trail, setTrail] = useState<Vec2[]>([]);
  const [pin, setPin] = useState<Vec2 | null>(null);
  const [dest, setDest] = useState("");
  const [place, setPlaceId] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Location | null>(null); // the place being changed, as the finger has it
  const held = useRef<{ grip: "move" | "turn"; dx: number; dy: number } | null>(null);
  useEffect(() => setDraft(null), [locations]); // kept: the places came back with it
  const setPlace = (id: string | null) => { setPlaceId(id); setEditing(false); setDest(id ?? ""); if (id) setPin(null); };
  const putPlace = (l: Location, to: Location, undo = true) => {
    setDraft(to);
    void api.editPlace(l.id, { x: to.x, y: to.y, theta: to.theta }).then(({ saved, detail }) => {
      if (!saved) {
        setDraft(null);
        toast(detail === "in_wall" ? t("places.inWall") : t("patrol.set.saveFail", { detail }), true);
      } else if (undo) toast(t("patrol.set.saved"), false, { label: t("toast.undo"), run: () => putPlace(to, l, false) });
    });
  };
  const [planned, setPlanned] = useState<Route | null>(null);
  const [routeMissing, setRouteMissing] = useState(false);
  const pose = state?.pose ?? null;
  const following = state?.route ?? null;

  useEffect(() => {
    if (!map) return;
    const img = new Image();
    img.onload = () => setImage(img);
    img.src = `data:image/png;base64,${map.image}`;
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
  const preview = useMemo<Target | null>(() => {
    if (pin) return { x: pin[0], y: pin[1], name: t("nav.pin") };
    if (location) return { x: location.x, y: location.y, name: location.name };
    return null;
  }, [pin, location, t]);

  const nav: MapState["nav"] = following
    ? {
      x: following.goal[0], y: following.goal[1], leg: following.leg, legs: following.legs,
      name: following.kind === "home" ? t("map.home") : following.name || t("nav.pin"), home: following.kind === "home",
    }
    : null;

  // Clear the pin once the robot gets there.
  const wasFollowing = useRef(following);
  useEffect(() => {
    const prev = wasFollowing.current;
    wasFollowing.current = following;
    if (prev && !following && pin && pose && Math.hypot(pose[0] - pin[0], pose[1] - pin[1]) < ARRIVED_M) setPin(null);
  }, [following, pin, pose]);

  // While driving: the rest of the server's route, from where the robot is now.
  const driving = useMemo<Route | null>(() => {
    if (!following || !pose) return null;
    const points: Vec2[] = [[pose[0], pose[1]], ...following.corners.slice(following.leg - 1).map((c) => [c[0], c[1]] as Vec2)];
    return { points, length: lengthOf(points) };
  }, [following, pose]);

  // Before Go: ask the server, again when the target or zones change, and every 2 s as the robot moves.
  const lastPlan = useRef({ at: 0, key: "", id: 0 });
  useEffect(() => {
    if (following || !preview || !pose || !map) {
      setPlanned(null);
      setRouteMissing(false);
      return;
    }
    const key = `${preview.x},${preview.y}|${JSON.stringify(zones)}|${map.map_id}`;
    const now = Date.now();
    if (key === lastPlan.current.key && now - lastPlan.current.at < REPLAN_MS) return;
    const id = lastPlan.current.id + 1;
    lastPlan.current = { at: now, key, id };
    void api.route({ x: preview.x, y: preview.y, reach: !pin, start: null }).then((r) => {
      if (lastPlan.current.id !== id) return;
      setPlanned(r);
      setRouteMissing(!r);
    });
  }, [following, preview, pin, pose, zones, map]);

  const route = following ? driving : planned;

  const value: MapState = {
    image, zones,
    addZone: (z) => { void add({ ...z, after_hours: false }).then((ok) => toast(t(ok ? "toast.zoneAdded" : "toast.zoneSaveFailed"), !ok)); },
    updateZone: (z) => { void update(z).then((ok) => toast(t(ok ? "toast.zoneResized" : "toast.zoneSaveFailed"), !ok)); },
    removeZone: (id) => { void remove(id).then((ok) => toast(t(ok ? "toast.zoneRemoved" : "toast.zoneSaveFailed"), !ok)); },
    clearZones: () => {
      const before = zones;
      void clear().then((ok) => {
        if (!ok) { toast(t("toast.zoneSaveFailed"), true); return; }
        toast(t("toast.zonesCleared", { n: before.length }), false, { label: t("toast.undo"), run: () => {
          void setZones(before).then((back) => toast(t(back ? "toast.zonesBack" : "toast.zoneSaveFailed"), !back));
        } });
      });
    },
    trail, clearTrail: () => {
      const before = trail;
      setTrail([]);
      toast(t("toast.trailCleared"), false, { label: t("toast.undo"), run: () => setTrail((now) => [...before, ...now]) });
    },
    pin, setPin: (p) => { setPin(p); if (p || place) setDest(""); setPlaceId(null); setEditing(false); },
    dest, setDest: (id) => { setDest(id); setPlaceId(null); setEditing(false); if (id) setPin(null); },
    place: locations.some((l) => l.id === place) ? place : null, setPlace, editing, setEditing, draft,
    tapPlace: (view, p) => {
      const hit = view && placeAt(view, p, locations, devicePixelRatio || 1);
      if (hit && hit.id !== place) setPlace(hit.id);
      return !!hit || editing; // while one is changed, a tap beside it does not leave it
    },
    facePlace: (yaw) => { const l = locations.find((l) => l.id === place); if (l) putPlace(l, { ...l, theta: yaw }); },
    grabPlace: (view, p) => {
      const l = editing ? locations.find((l) => l.id === place) : undefined;
      const grip = l && !shelves.some((s) => s.home === l.id) ? gripOf(view, p, l, devicePixelRatio || 1) : null;
      held.current = grip && l ? { grip, dx: l.x - p[0], dy: l.y - p[1] } : null;
      return !!grip;
    },
    dragPlace: (p) => {
      const h = held.current, l = draft ?? locations.find((l) => l.id === place);
      if (!h || !l) return false;
      setDraft(h.grip === "move" ? { ...l, x: p[0] + h.dx, y: p[1] + h.dy } : { ...l, theta: Math.atan2(p[1] - l.y, p[0] - l.x) });
      return true;
    },
    dropPlace: (moved) => {
      const l = locations.find((l) => l.id === place), was = held.current;
      held.current = null;
      if (was && moved && l && draft) putPlace(l, draft);
      return !!was;
    },
    nav, preview, route, routeMissing,
    goDest: () => {
      if (!location) { toast(t("toast.chooseFirst")); return; }
      if (dryFirst) { tryFirst({ kind: "place", place: location.id, x: null, y: null, yaw: null, route: null, name: location.name }); return; }
      const sent = link.act({ t: "goto", id: location.id });
      toast(sent ? t("toast.goTo", { name: location.name }) : t("toast.someoneElse"), !sent);
    },
    goPin: () => {
      if (!pin || !planned) return;
      if (dryFirst) { tryFirst({ kind: "point", x: pin[0], y: pin[1], yaw: null, place: null, route: null, name: t("nav.pin") }); return; }
      const sent = link.act({ t: "goto_pose", x: pin[0], y: pin[1], yaw: null, name: "", via: [] });
      toast(sent ? t("toast.goTo", { name: t("nav.pin") }) : t("toast.someoneElse"), !sent);
    },
    goHome: () => {
      if (dryFirst) { tryFirst({ kind: "home", x: null, y: null, yaw: null, place: null, route: null, name: t("label.charger") }); return; }
      if (!link.act({ t: "home" })) { toast(t("toast.someoneElse"), true); return; }
      toast(t("toast.home"));
    },
    canDry, dry: dryFirst, setDry,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useMapState(): MapState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useMapState needs MapStateProvider");
  return v;
}

/** "12.4 m, about 45 s" for a route. */
const ALMOST_S = 8; // less time left than this: "almost there"

export function useRouteSummary(): (r: Route) => string {
  const { t } = useI18n();
  const caps = useCaps();
  return (r) => {
    const sec = r.length / (caps?.nav_speed || 0.3);
    if (sec < ALMOST_S) return t("route.almost", { distance: r.length.toFixed(1) }); // "about 5 s" would stand still here
    const time = sec < 90 ? t("route.seconds", { n: Math.round(sec / 5) * 5 }) : t("route.minutes", { n: Math.round(sec / 60) });
    return t("route.summary", { distance: r.length.toFixed(1), time });
  };
}
