import { useCallback, useEffect, useState } from "react";
import type { Zone, ZonesDoc } from "../api/protocol";
import { api } from "../api/rest";
import { useRobot } from "./robot";

/** 8 hex characters. crypto.randomUUID() would be simpler, but browsers only offer it over HTTPS or on
 *  localhost, and the cockpit is usually opened over plain HTTP on a local network or VPN. */
function newId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Keep-out zones live on the server (per map); reload whenever someone changes them. */
export function useZones() {
  const { state } = useRobot();
  return useRects(api.zones, api.saveZones, state?.map_id, state?.zones_rev);
}

/** Record-only areas (per map): what patrols find changed there is written down, never alerted. */
export function useRecordOnly() {
  const { state } = useRobot();
  return useRects(api.recordOnly, api.saveRecordOnly, state?.map_id, undefined);
}

function useRects(load: () => Promise<ZonesDoc | null>, store: (z: Zone[]) => Promise<ZonesDoc | null>,
  mapId: string | null | undefined, rev: number | undefined) {
  const [zones, setZones] = useState<Zone[]>([]);

  useEffect(() => {
    if (!mapId) return;
    void load().then((doc) => { if (doc) setZones(doc.zones); });
  }, [rev, mapId, load]);

  const save = useCallback(async (next: Zone[]) => {
    setZones(next); // shown at once (a zone let go after resizing stays put); the server's copy then replaces it
    const doc = await store(next);
    if (doc) setZones(doc.zones);
    else void load().then((d) => { if (d) setZones(d.zones); });
    return !!doc;
  }, [load, store]);

  return {
    zones,
    add: (z: Omit<Zone, "id">) => save([...zones, { ...z, id: newId() }]),
    update: (z: Zone) => save(zones.map((old) => (old.id === z.id ? z : old))),
    remove: (id: string) => save(zones.filter((z) => z.id !== id)),
    clear: () => save([]),
  };
}
