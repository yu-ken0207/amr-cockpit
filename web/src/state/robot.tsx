import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { canAct, isOwner, mayRun, RobotLink, type LinkSnapshot } from "../api/link";
import type { CameraInfo, Capabilities, Feature, Location, MapInfo, Shelf } from "../api/protocol";
import { api } from "../api/rest";

export interface StaticData {
  map: MapInfo | null;
  locations: Location[];
  shelves: Shelf[];
  camInfo: Record<string, CameraInfo>;
  volume: number | null;
  reloadShelves: () => void;
}

const link = new RobotLink();
link.start();

const LinkContext = createContext(link);
const StaticContext = createContext<StaticData | null>(null);

/** Static data is loaded once the server says hello (after sign-in), and the map again when it changes. */
export function RobotProvider({ children }: { children: ReactNode }) {
  const snap = useSyncExternalStore(link.subscribe, () => link.snapshot);
  const [data, setData] = useState<Omit<StaticData, "reloadShelves">>({
    map: null, locations: [], shelves: [], camInfo: {}, volume: null,
  });
  const caps = snap.hello?.robot.capabilities;
  const mapId = snap.state?.map_id ?? null;
  const placesRev = snap.state?.places_rev ?? 0;

  const reloadShelves = useCallback(() => {
    void api.shelves().then((s) => setData((d) => ({ ...d, shelves: s ?? [] })));
  }, []);

  // a shelf picked up or set down has moved: where shelves stand now
  const aboard = snap.state?.status?.shelf ?? null;
  const wasAboard = useRef(aboard);
  useEffect(() => {
    if (wasAboard.current !== aboard && caps?.features.includes("shelves")) reloadShelves();
    wasAboard.current = aboard;
  }, [aboard, caps, reloadShelves]);

  useEffect(() => {
    if (!caps) return;
    const has = (f: Feature) => caps.features.includes(f);
    void Promise.all([
      has("navigation") ? api.locations() : null,
      has("shelves") ? api.shelves() : null,
      Promise.all(caps.cameras.map(async (c) => [c.id, await api.cameraInfo(c.id)] as const)),
      has("volume") ? api.volume() : null,
    ]).then(([locations, shelves, infos, vol]) => setData((d) => ({
      ...d,
      locations: locations ?? [],
      shelves: shelves ?? [],
      camInfo: Object.fromEntries(infos.filter((e): e is [string, CameraInfo] => !!e[1])),
      volume: vol?.volume ?? null,
    })));
  }, [caps]);

  useEffect(() => {
    if (!caps?.features.includes("map") || !mapId) return;
    void api.map().then((map) => setData((d) => ({ ...d, map })));
  }, [caps, mapId]);

  // saved places: again with a new map, and whenever they change on the robot (the server follows it)
  useEffect(() => {
    if (!caps?.features.includes("navigation") || !mapId) return;
    void api.locations().then((l) => setData((d) => ({ ...d, locations: l ?? [] })));
  }, [caps, mapId, placesRev]);

  return (
    <LinkContext.Provider value={link}>
      <StaticContext.Provider value={{ ...data, reloadShelves }}>{children}</StaticContext.Provider>
    </LinkContext.Provider>
  );
}

export const useLink = () => useContext(LinkContext);

/** Latest robot state; the server pushes it ten times a second. `canAct`: this page has control, or nobody does
 *  (its first command then takes control; see RobotLink.act). `mayRun`: its role lets it run the robot at all. */
export function useRobot(): LinkSnapshot & { isOwner: boolean; canAct: boolean; mayRun: boolean } {
  const l = useLink();
  const snap = useSyncExternalStore(l.subscribe, () => l.snapshot);
  return { ...snap, isOwner: isOwner(snap), canAct: canAct(snap), mayRun: mayRun(snap) };
}

export function useStatic(): StaticData {
  const d = useContext(StaticContext);
  if (!d) throw new Error("useStatic needs RobotProvider");
  return d;
}

/** What this robot can do; null until connected. */
export function useCaps(): Capabilities | null {
  return useRobot().hello?.robot.capabilities ?? null;
}

export function useFeature(f: Feature): boolean {
  return useCaps()?.features.includes(f) ?? false;
}

export const isCharging = (power?: string) => power === "charging" || power === "full";
