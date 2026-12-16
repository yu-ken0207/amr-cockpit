import type { PatrolSettings, PatrolSettingsUpdate } from "../../api/protocol";
import type { Lang } from "../../i18n";

export const SECTIONS = ["robot", "notify", "hours", "sentry", "guard", "events", "compare", "display"] as const;
export type Section = (typeof SECTIONS)[number];

/** What the server is sent to store `doc`: the whole of it, messages in the page's language. */
export function toUpdate(doc: PatrolSettings, language: Lang): PatrolSettingsUpdate {
  return {
    events: doc.events, compare: doc.compare, hours: doc.hours, sentry: doc.sentry, guard: doc.guard,
    messages: { ...doc.messages, language },
  };
}

/** A typed number kept within what the server takes; what is not a number gives null (the field goes back). */
export function within(text: string, lo: number, hi: number, step: number): number | null {
  const v = Number(text);
  if (text.trim() === "" || !Number.isFinite(v)) return null;
  const snapped = Math.round(v / step) * step;
  return Math.min(hi, Math.max(lo, Number(snapped.toFixed(4))));
}
