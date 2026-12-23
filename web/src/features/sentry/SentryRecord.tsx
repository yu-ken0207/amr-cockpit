import { useState } from "react";
import type { SentryEvent, SentrySession } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useStatic } from "../../state/robot";
import { useMapState } from "../map/mapState";
import type { PaintLeg, PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import styles from "../patrol/patrol.module.css";
import { ReportButtons, nightOf } from "../reports/Reports";
import { StandingButton, useEventName } from "./Standing";

const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const photo = (s: SentrySession, name: string) => `api/sentry/sessions/${s.id}/photos/${name}`;
const COLOR = { person: "#3aa0d8", person_down: "#ff453a", smoke: "#ff453a" } as const;
const UNSURE = "#8e8e93"; // somebody lying down perhaps: told, not guarded

/** A stretch of the sentry in the records: where it walked, what it saw, and how it went. */
export function SentryRecord({ session: s }: { session: SentrySession }) {
  const { t } = useI18n();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const eventName = useEventName();
  const [changed, setChanged] = useState<Record<string, SentryEvent>>({}); // what "a thing standing there" changed
  const events = s.events.map((e) => changed[e.id] ?? e);
  const end = s.ended ?? Date.now() / 1000;
  const minutes = Math.round(s.walks.reduce((a, w) => a + ((w.ended ?? end) - w.started), 0) / 60);
  const metres = Math.round(s.walks.reduce((a, w) => a + w.distance, 0));
  const legs: PaintLeg[] = s.walks.filter((w) => w.path.length > 1).map((w) => ({ points: w.path, kind: "driven" }));
  const stops: PaintStop[] = events.map((e, i) => ({
    x: e.x ?? e.from_x, y: e.y ?? e.from_y, text: String(i + 1), color: e.unsure ? UNSURE : COLOR[e.kind],
    label: `${i + 1} ${eventName(e)}`,
  }));
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops, legs, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), pose: null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
  });
  return (
    <>
      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} />
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
      </div>
      <div className={styles.right}>
        <div className={styles.group}>
          {t("sentry.record.tag")}{t("sep")}{t("sentry.record.span", { start: hhmm(s.started), end: s.ended ? hhmm(s.ended) : "--:--" })}
          {t("sep")}{t(`sentry.record.outcome.${s.outcome}`)}{s.onboard ? `${t("paren", { x: t("patrol.onboardTag") })}` : ""}
        </div>
        <p className={styles.hint}>
          {t("sentry.record.walks", { n: s.walks.length, min: minutes, m: metres })}<br />
          {t("sentry.record.points", { seen: s.seen, points: s.points })}<br />
          {s.areas.map((a, k) => (
            <span key={a.id}>{t("sentry.record.area", { name: a.name || `${t("sentry.title")} ${k + 1}`, every: a.every_min,
              late: a.late, worst: Math.round(a.worst_min) })}<br /></span>
          ))}
          {s.unreachable.length > 0 && <>{t("sentry.record.unreachable", { n: s.unreachable.length })}<br /></>}
          {s.pauses.length > 0 && t("sentry.record.pauses", { n: s.pauses.length })}
        </p>
        <ReportButtons path={`night/${nightOf(s.started)}`} label={t("report.night")} />
        <div className={styles.group}>{t("sentry.record.events")}</div>
        {!events.length && <p className={styles.empty}>{t("sentry.record.none")}</p>}
        {events.map((e, i) => (
          <div key={e.id} className={styles.item}>
            <div className={styles.itemTitle}>{i + 1}. {eventName(e)} <small>{hhmm(e.at)}</small></div>
            {e.note && <div className={styles.itemSub}>{e.note}</div>}
            {e.photo && (
              <a href={photo(s, e.photo)} target="_blank" rel="noreferrer">
                <img src={photo(s, e.photo)} alt={eventName(e)} loading="lazy"
                  style={{ width: "100%", borderRadius: 8, marginTop: 6 }} />
              </a>
            )}
            <div style={{ marginTop: 6 }}>
              <StandingButton session={s.id} ev={e} onChange={(got) => setChanged((c) => ({ ...c, [got.id]: got }))} />
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
