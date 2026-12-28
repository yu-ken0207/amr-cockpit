import { useState } from "react";
import type { GuardSession } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot, useStatic } from "../../state/robot";
import { useMapState } from "../map/mapState";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import styles from "../patrol/patrol.module.css";
import { guardLayers } from "./GuardPanel";

const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);

/** A guard in the records: where it stood, each time somebody (perhaps) turned up and its pictures, how it ended. */
export function GuardRecord({ session: s }: { session: GuardSession }) {
  const { t } = useI18n();
  const { map, locations } = useStatic();
  const { hello } = useRobot();
  const [open, setOpen] = useState<string[]>([]);  // photos shown as they were taken
  const ms = useMapState();
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), pose: null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
      ...guardLayers({ spot: s.spot, marks: s.sightings }),
    } : null,
  });
  const img = (name: string, alt: string, originals: string[]) => {
    const shown = open.includes(name);
    const src = shown ? api.guardOriginal(s.id, name) : api.guardPhoto(s.id, name);
    return (
      <>
        <a href={src} target="_blank" rel="noreferrer">
          <img src={src} alt={alt} loading="lazy" style={{ width: "100%", borderRadius: 8, marginTop: 6 }} />
        </a>
        {originals.includes(name) && hello?.user.role === "admin" && (
          <button className="btn" onClick={() => setOpen(shown ? open.filter((n) => n !== name) : [...open, name])}>
            {t(shown ? "guard.photo.masked" : "guard.photo.original")}
          </button>
        )}
      </>
    );
  };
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
          {t("guard.record.tag")}{t("sep")}{t(s.where === "dock" ? "guard.at.dock" : "guard.at.spot")}{t("sep")}
          {hhmm(s.started)}–{s.ended ? hhmm(s.ended) : "--:--"}{t("sep")}{t(`guard.record.outcome.${s.outcome}` as UiKey)}
        </div>
        {s.charges > 0 && <p className={styles.hint}>{t("guard.record.charges", { n: s.charges })}</p>}
        <div className={styles.group}>{t("guard.record.sightings")}</div>
        {!s.sightings.length && <p className={styles.empty}>{t("guard.record.none")}</p>}
        {s.sightings.map((g, i) => (
          <div key={g.id} className={styles.item}>
            <div className={styles.itemTitle}>
              {i + 1}. {t(`guard.verdict.${g.verdict}` as UiKey)} <small>{hhmm(g.at)}{g.left ? `–${hhmm(g.left)}` : ""}</small>
            </div>
            <div className={styles.itemSub}>
              {[t(`guard.by.${g.by}` as UiKey), g.told ? t("guard.record.told") : "", g.quiet ? t("guard.record.quiet") : ""]
                .filter(Boolean).join(t("sep"))}
            </div>
            {g.photo && img(g.photo, t("guard.photo.dark"), g.originals)}
            {g.lit_photo && img(g.lit_photo, t("guard.photo.lit"), g.originals)}
          </div>
        ))}
      </div>
    </>
  );
}
