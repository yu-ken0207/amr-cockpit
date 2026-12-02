import type { GuardSighting } from "../../api/protocol";

/** How long a guard started now lasts. */
export const UNTIL = ["30m", "1h", "morning", "stop"] as const;
export type UntilChoice = (typeof UNTIL)[number];

/** When a guard started at `now` with this choice ends (Unix s); null until Stop. The morning is the next 06:00. */
export function untilOf(choice: UntilChoice, now: Date): number | null {
  const s = now.getTime() / 1000;
  if (choice === "stop") return null;
  if (choice === "30m") return s + 30 * 60;
  if (choice === "1h") return s + 60 * 60;
  const morning = new Date(now);
  morning.setHours(6, 0, 0, 0);
  if (morning <= now) morning.setDate(morning.getDate() + 1);
  return morning.getTime() / 1000;
}

/** A sighting's colour on the map: red somebody, grey perhaps or unseen, blue not a person. */
export const MARK_COLOR: Record<GuardSighting["verdict"], string> = {
  person: "#ff453a", unsure: "#8e8e93", not_person: "#0a84ff", unseen: "#8e8e93",
};
