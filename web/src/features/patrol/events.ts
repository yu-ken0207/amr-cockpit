/** The built-in patrol events' names, by event id: what the settings and the records call them. */
export const BUILTIN_EVENTS = {
  person_down: "patrol.event.person_down", smoke_fire: "patrol.event.smoke_fire", new_object: "patrol.event.new_object",
  gone: "patrol.event.gone", door_open: "patrol.event.door_open", after_hours: "patrol.event.after_hours",
  check_failed: "patrol.event.check_failed",
} as const;

export const isBuiltinEvent = (id: string): id is keyof typeof BUILTIN_EVENTS => id in BUILTIN_EVENTS;

/** Who asked for a closer look: an agent by its name ("agent:<name>"), or the event whose reaction it was. */
export function lookAsker(event: string): { agent: string } | { event: string } {
  return event.startsWith("agent:") ? { agent: event.slice(6) } : { event };
}
