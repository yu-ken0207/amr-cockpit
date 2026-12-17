import type { Note } from "../../api/protocol";
import type { UiKey } from "../../i18n";

const OWN = ["taken_over", "estop", "cancelled", "dock_failed", "route_failed", "route_stuck", "no_camera", "command_failed", "low_battery"];

/** Why a plan (or a fleet task, which runs as one) stopped or failed, in words: its own reasons, else a note code. */
export function whyText(why: string, t: (k: UiKey) => string, note: (n: Note) => string): string {
  if (OWN.includes(why)) return t(`assistant.why.${why}` as UiKey);
  return note({ code: why } as Note) || why;
}
