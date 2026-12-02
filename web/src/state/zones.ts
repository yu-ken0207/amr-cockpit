import { useCallback, useEffect, useState } from "react";
import type { KeepOut, SentryArea, Zone } from "../api/protocol";
import { api } from "../api/rest";
import { useRobot } from "./robot";

/** 8 hex characters. crypto.randomUUID() would be simpler, but browsers only offer it over HTTPS or on
 *  localhost, and the cockpit is usually opened over plain HTTP on a local network or VPN. */
function newId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
}

const loadZones = () => api.zones().then((d) => d?.zones ?? null);
const storeZones = (z: KeepOut[]) => api.saveZones(z).then((d) => d?.zones ?? null);
const loadRecordOnly = () => api.recordOnly().then((d) => d?.zones ?? null);
const storeRecordOnly = (z: Zone[]) => api.saveRecordOnly(z).then((d) => d?.zones ?? null);
const loadSentryAreas = () => api.sentryAreas().then((d) => d?.areas ?? null);
const loadSentryRange = () => api.sentryRange().then((d) => d?.zones ?? null);
const storeSentryRange = (z: Zone[]) => api.saveSentryRange(z).then((d) => d?.zones ?? null);
const storeSentryAreas = (a: SentryArea[]) => api.saveSentryAreas(a).then((d) => d?.areas ?? null);

/** Keep-out zones live on the server (per map); reload whenever someone changes them. */
export function useZones() {
  const { state } = useRobot();
  return useRects(loadZones, storeZones, state?.map_id, state?.zones_rev);
}

/** Record-only areas (per map): what patrols find changed there is written down, never alerted. */
export function useRecordOnly() {
  const { state } = useRobot();
  return useRects(loadRecordOnly, storeRecordOnly, state?.map_id, undefined);
}

/** The sentry's priority areas (per map): their points are seen at least every so many minutes (sentry.py). */
export function useSentryAreas() {
  const { state } = useRobot();
  return useRects(loadSentryAreas, storeSentryAreas, state?.map_id, undefined);
}

/** The sentry's range (per map, one at most): it walks only inside it; none, the whole map (sentry.py). */
export function useSentryRange() {
  const { state } = useRobot();
  return useRects(loadSentryRange, storeSentryRange, state?.map_id, undefined);
}

function useRects<T extends Zone>(load: () => Promise<T[] | null>, store: (z: T[]) => Promise<T[] | null>,
  mapId: string | null | undefined, rev: number | undefined) {
  const [zones, setZones] = useState<T[]>([]);

  useEffect(() => {
    if (!mapId) return;
    void load().then((got) => { if (got) setZones(got); });
  }, [rev, mapId, load]);

  const save = useCallback(async (next: T[]) => {
    setZones(next); // shown at once (a zone let go after resizing stays put); the server's copy then replaces it
    const got = await store(next);
    if (got) setZones(got);
    else void load().then((d) => { if (d) setZones(d); });
    return !!got;
  }, [load, store]);

  return {
    zones,
    add: (z: Omit<T, "id">) => save([...zones, { ...z, id: newId() } as T]),
    update: (z: T) => save(zones.map((old) => (old.id === z.id ? z : old))),
    remove: (id: string) => save(zones.filter((z) => z.id !== id)),
    clear: () => save([]),
    set: save, // all of them at once: what an undo puts back
  };
}
