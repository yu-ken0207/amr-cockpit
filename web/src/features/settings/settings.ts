import type { PatrolSettings, Role, PatrolSettingsUpdate } from "../../api/protocol";
import type { Lang } from "../../i18n";

export const SECTIONS = ["robot", "notify", "incidents", "hours", "sentry", "guard", "events", "compare", "models", "places", "orders", "memory", "shortcuts", "phone", "accounts", "audit", "display"] as const;
export type Section = (typeof SECTIONS)[number];

/** The few most people come for; the rest are a level down, under More. */
const COMMON: readonly Section[] = ["notify", "display", "phone"];

/** A long list in two: what is shown at once and what is under More. A short one stays whole. */
export function levels(sections: readonly Section[]): { first: readonly Section[]; more: readonly Section[] } {
  if (sections.length <= COMMON.length + 2) return { first: sections, more: [] };
  return { first: COMMON.filter((k) => sections.includes(k)), more: sections.filter((k) => !COMMON.includes(k)) };
}

/** The sections a role sees: what only an admin may change is not shown to the others. */
export const sectionsFor = (role: Role): readonly Section[] => (role === "admin" ? SECTIONS
  : [...(role === "operator" ? ["orders", "memory", "shortcuts"] as const : []), "phone", "accounts", "display"]);

/** What the server is sent to store `doc`: the whole of it, messages in the page's language. */
export function toUpdate(doc: PatrolSettings, language: Lang): PatrolSettingsUpdate {
  return {
    events: doc.events, compare: doc.compare, hours: doc.hours, sentry: doc.sentry, guard: doc.guard, incidents: doc.incidents,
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
