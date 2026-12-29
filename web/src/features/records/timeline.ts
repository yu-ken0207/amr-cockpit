import type { CaptureRun, DeliveryRun, DriveSummary, EvidencePhoto, FindRun, GuardSession, Incident, PatrolRun, SentrySession } from "../../api/protocol";
import type { UiKey } from "../../i18n";
import { lookAt, missedStops, outcomeOf } from "../patrol/logic";

/** What the timeline is filtered by. */
export const GROUPS = ["incident", "patrol", "watch", "photo", "drive", "task"] as const;
export type Group = (typeof GROUPS)[number];

/** Everything kept that happened, as the server lists each kind; null: not answered (yet). */
export interface Kept {
  runs: PatrolRun[];
  incidents: Incident[] | null;
  sentries: SentrySession[] | null;
  guards: GuardSession[] | null;
  photos: EvidencePhoto[] | null;
  drives: DriveSummary[] | null;
  finds: FindRun[] | null;
  deliveries: DeliveryRun[] | null;
  captures: CaptureRun[] | null;
}

export interface Entry {
  group: Group;
  tag: UiKey;
  id: string;
  at: number; // when it began
  title: string;
  note: string;
  photo: string | null;
  look: boolean; // somebody has to look at it
}

/** The one name of an entry among all kinds. */
export const keyOf = (e: Entry) => `${e.tag}/${e.id}`;

/** What is left once those looked at are hidden: an incident still open always is. */
export const unlooked = (all: Entry[], seen: Set<string>) => all.filter((e) => !seen.has(keyOf(e)) || (e.group === "incident" && e.look));

type T = (k: UiKey, p?: Record<string, string | number>) => string;
const enc = encodeURIComponent;
const minutes = (from: number, to: number) => Math.max(1, Math.round((to - from) / 60));

function patrol(r: PatrolRun, t: T): Entry {
  const missed = missedStops(r), outcome = outcomeOf(r);
  const how = outcome === "incomplete" && missed.length <= 2 ? t("patrol.outcome.notReached", { names: missed.map((s) => s.name).join(t("changed.sep")) })
    : t(`patrol.outcome.${outcome}` as UiKey, { n: missed.length });
  const changes = r.changes.filter((c) => !c.normal).length;
  const shot = r.stops.flatMap((s) => s.photos)[0];
  return {
    group: "patrol", tag: "chip.patrol", id: r.id, at: r.started, title: t("records.patrol", { name: r.name, how }),
    note: [r.trial && t("records.trial"), changes > 0 && t("records.changes", { n: changes })].filter(Boolean).join(t("sep")),
    photo: shot ? `api/patrol/runs/${enc(r.id)}/photos/${enc(shot)}` : null, look: lookAt(r) > 0,
  };
}

/** All of it as one list, the newest first; `since` (unix s): what began before it is left out. */
export function timeline(k: Kept, t: T, since = 0): Entry[] {
  const out: Entry[] = [
    ...k.runs.map((r) => patrol(r, t)),
    ...(k.incidents ?? []).map((i): Entry => ({
      group: "incident", tag: "incident.title", id: i.id, at: i.at, title: i.title,
      note: [i.where, i.state === "closed" && t(`incident.outcome.${i.outcome ?? "real"}` as UiKey)].filter(Boolean).join(t("sep")),
      photo: i.photo?.replace(/^\//, "") ?? null, look: i.state !== "closed",
    })),
    ...(k.sentries ?? []).map((s): Entry => {
      const shot = s.events.find((e) => e.photo)?.photo;
      return {
        group: "watch", tag: "chip.sentry", id: s.id, at: s.started,
        title: t(s.events.length ? "records.sentry" : s.seen ? "records.sentry.none" : "records.sentry.nowhere", { how: t(`sentry.record.outcome.${s.outcome}` as UiKey), n: s.events.length }),
        note: t("records.sentry.seen", { seen: s.seen, points: s.points }),
        photo: shot ? `api/sentry/sessions/${enc(s.id)}/photos/${enc(shot)}` : null, look: false,
      };
    }),
    ...(k.guards ?? []).map((g): Entry => ({
      group: "watch", tag: "chip.guard", id: g.id, at: g.started,
      title: t(g.sightings.length ? "records.guard" : "records.guard.none",
        { how: t(`guard.record.outcome.${g.outcome}` as UiKey), n: g.sightings.length }),
      note: t(g.where === "dock" ? "guard.at.dock" : "guard.at.spot"), photo: null, look: false,
    })),
    ...(k.photos ?? []).map((p): Entry => ({
      group: "photo", tag: "chip.photos", id: p.id, at: +new Date(p.time.replace(" ", "T")) / 1000,
      title: t("records.photos", { n: p.cameras.length }), note: "",
      photo: p.cameras[0] ? `api/photos/${enc(p.id)}/${enc(p.cameras[0])}.jpg` : null, look: false,
    })),
    ...(k.drives ?? []).map((d): Entry => ({
      group: "drive", tag: "nav.drive", id: d.id, at: d.started,
      title: d.ended == null ? t("chip.drives.rec") : t("records.drive", { min: minutes(d.started, d.ended), m: Math.round(d.distance) }),
      note: [d.by, d.estops > 0 && t("drive.estops", { n: d.estops })].filter(Boolean).join(t("sep")), photo: null, look: false,
    })),
    ...(k.finds ?? []).map((f): Entry => ({
      group: "task", tag: "chip.find", id: f.id, at: f.started,
      title: t("records.find", { what: f.request.what, how: t(`find.outcome.${f.outcome}` as UiKey) }), note: f.found[0]?.note ?? "",
      photo: f.found[0] ? `api/find/runs/${enc(f.id)}/photos/${enc(f.found[0].photo)}` : null, look: false,
    })),
    ...(k.deliveries ?? []).map((d): Entry => ({
      group: "task", tag: "chip.shelf", id: d.id, at: d.started,
      title: t("records.delivery", { shelf: d.shelf_name, to: d.to_name, how: t(`records.delivery.${d.outcome}` as UiKey) }),
      note: d.received_by ?? "", photo: null, look: false,
    })),
    ...(k.captures ?? []).map((c): Entry => ({
      group: "task", tag: "patrol.tab.capture", id: c.id, at: c.started,
      title: t("records.capture", { name: c.name, how: t(`capture.outcome.${c.outcome}` as UiKey) }), note: t("records.photos.n", { n: c.photos }),
      photo: null, look: false,
    })),
  ];
  return out.filter((e) => e.at >= since).sort((a, b) => b.at - a.at);
}
