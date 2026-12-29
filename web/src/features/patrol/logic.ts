import type { CaptureSchedule, PatrolRoute, PatrolRun } from "../../api/protocol";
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

/** When a schedule next starts (local time): its weekly times over the next eight days (days from Monday, 0, as the
 *  server's; not on dates it skips) and its single date-times ("YYYY-MM-DDTHH:MM", a capture plan's); null if never. */
export function nextStart(s: Pick<CaptureSchedule, "enabled" | "times" | "days" | "skip"> & { once?: string[] },
                          now = new Date()): Date | null {
  if (!s.enabled) return null;
  const at = (s.once ?? []).map((o) => new Date(o)).filter((d) => d > now); // no offset: local time
  for (let d = 0; d < 8; d++) {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() + d);
    const iso = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
    if (!s.days.includes((day.getDay() + 6) % 7) || s.skip.includes(iso)) continue;
    const today = [...s.times].sort().map((hm) => {
      const [h, m] = hm.split(":").map(Number);
      return new Date(day.getFullYear(), day.getMonth(), day.getDate(), h, m);
    }).find((x) => x > now);
    if (today) {
      at.push(today);
      break;
    }
  }
  return at.sort((x, y) => +x - +y)[0] ?? null;
}

/** When a scheduled route runs next: only once its trial run matches. */
export function nextRun(r: PatrolRoute, now = new Date()): Date | null {
  return r.validated ? nextStart(r.schedule, now) : null;
}

/** "11/13 22:00" */
export function shortWhen(d: Date): string {
  return `${d.getMonth() + 1}/${d.getDate()} ${d.toTimeString().slice(0, 5)}`;
}

/** The stops a run should have reached and did not. One in a zone closed after hours is left out on purpose. */
export const missedStops = (r: PatrolRun) => r.stops.filter((s) => s.state !== "reached" && s.reason?.code !== "goal_after_hours");

/** How a run ended; one that only left out what is closed after hours is complete (runs kept from before say "incomplete"). */
export const outcomeOf = (r: PatrolRun): PatrolRun["outcome"] => (r.outcome === "incomplete" && r.stops.some((s) => s.state !== "reached") && !missedStops(r).length ? "completed" : r.outcome);

/** When a run last needed someone to look (server time, s), or 0: it ended with a stop not reached, stopped, skipped,
 *  missed or away from the dock, or with a finding; or an agent judged something on it abnormal. */
export function lookAt(r: PatrolRun): number {
  const problem = r.outcome !== "running" &&
    (outcomeOf(r) !== "completed" || !r.docked || r.findings.some((f) => f.stage === "finding" && !f.normal));
  const ai = r.annotations.filter((a) => a.verdict === "abnormal").map((a) => a.at);
  return Math.max(problem ? r.ended ?? r.started : 0, ...ai);
}
