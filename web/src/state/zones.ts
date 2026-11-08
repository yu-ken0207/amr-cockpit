import { useCallback, useEffect, useState } from "react";
import type { Zone } from "../api/protocol";
import { api } from "../api/rest";
import { useRobot } from "./robot";

/** Keep-out zones live on the server (per map); reload whenever someone changes them. */
export function useZones() {
  const { state } = useRobot();
  const rev = state?.zones_rev;
  const mapId = state?.map_id;
  const [zones, setZones] = useState<Zone[]>([]);

  useEffect(() => {
    if (!mapId) return;
    void api.zones().then((doc) => { if (doc) setZones(doc.zones); });
  }, [rev, mapId]);

  const save = useCallback(async (next: Zone[]) => {
    const doc = await api.saveZones(next);
    if (doc) setZones(doc.zones);
    return !!doc;
  }, []);

  return {
    zones,
    add: (z: Omit<Zone, "id">) => save([...zones, { ...z, id: crypto.randomUUID().slice(0, 8) }]),
    clear: () => save([]),
  };
}
