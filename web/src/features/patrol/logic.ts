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
