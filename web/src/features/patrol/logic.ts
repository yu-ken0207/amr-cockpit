import type { PatrolRoute } from "../../api/protocol";
import type { UiKey } from "../../i18n/en";

/** "north" etc. for a heading in the map frame (0 is east, counter-clockwise). */
export function dirKey(yaw: number): UiKey {
  return `dir.${((Math.round(yaw / (Math.PI / 4)) % 8) + 8) % 8}` as UiKey;
}

/** What a route needs before it can run on a schedule. */
export function routeStatus(r: PatrolRoute): { key: UiKey; tone: "go" | "warn" } {
  if (r.validated && r.schedule.enabled) return { key: "patrol.status.scheduled", tone: "go" };
  if (r.validated) return { key: "patrol.status.ready", tone: "go" };
  if (r.trial) return { key: "patrol.status.stale", tone: "warn" };
  return { key: "patrol.status.needsTrial", tone: "warn" };
}

/** When a scheduled route runs next (local time), within the next eight days; null if never. */
export function nextRun(r: PatrolRoute, now = new Date()): Date | null {
  const s = r.schedule;
  if (!s.enabled || !r.validated || !s.times.length) return null;
  for (let d = 0; d < 8; d++) {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() + d);
    const iso = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
    if (!s.days.includes((day.getDay() + 6) % 7) || s.skip.includes(iso)) continue;
    for (const hm of [...s.times].sort()) {
      const [h, m] = hm.split(":").map(Number);
      const at = new Date(day.getFullYear(), day.getMonth(), day.getDate(), h, m);
      if (at > now) return at;
    }
  }
  return null;
}
