import { useEffect, useState } from "react";
import { api } from "../../api/rest";
import type { PatrolRun } from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { useStatic } from "../../state/robot";
import { useMapState } from "../map/mapState";
import type { PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import { usePatrol } from "./patrolState";
import styles from "./patrol.module.css";

const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const hhmmss = (t: number) => new Date(t * 1000).toTimeString().slice(0, 8);
const mss = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

export function outcomeChip(run: PatrolRun): { key: UiKey; n?: number; tone: string } {
  const missing = run.stops.filter((s) => s.state !== "reached").length;
  switch (run.outcome) {
    case "completed": return { key: "patrol.outcome.completed", tone: styles.go! };
    case "incomplete": return { key: "patrol.outcome.incomplete", n: missing, tone: styles.orange! };
    case "running": return { key: "patrol.outcome.running", tone: styles.blue! };
    case "aborted": return { key: "patrol.outcome.aborted", tone: styles.orange! };
    case "skipped": return { key: "patrol.outcome.skipped", tone: "" };
    default: return { key: "patrol.outcome.missed", tone: "" };
  }
}

/** Patrol records: each run by day, where its stops were and how each went, with the photos. */
export function RecordsPage() {
  const { t, note } = useI18n();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const pd = usePatrol();
  const [selId, setSelId] = useState<string | null>(null);
  const [big, setBig] = useState<{ src: string; caption: string } | null>(null);
  const { markSeen } = pd;

  useEffect(markSeen, [markSeen]); // looking at the records clears the dot on the patrol button

  const run = pd.runs.find((r) => r.id === selId) ?? pd.runs[0] ?? null;
  const days = new Map<string, PatrolRun[]>();
  for (const r of pd.runs) days.set(r.id.slice(0, 8), [...(days.get(r.id.slice(0, 8)) ?? []), r]);
  const dayLabel = (key: string) => {
    const d = new Date(Number(key.slice(0, 4)), Number(key.slice(4, 6)) - 1, Number(key.slice(6, 8)));
    return `${d.getMonth() + 1}/${d.getDate()} (${t(`day.${(d.getDay() + 6) % 7}` as UiKey)})`;
  };

  const stops: PaintStop[] = (run?.stops ?? []).map((s, i) => ({
    x: s.x, y: s.y, label: `${i + 1} ${s.name}`,
    text: s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : String(i + 1),
    color: s.state === "reached" ? "#30d158" : s.state === "skipped" ? "#ff453a" : "#8e8e93",
  }));
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"),
      pose: null, labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
  });

  const reached = run ? run.stops.filter((s) => s.state === "reached").length : 0;
  return (
    <div className={styles.body}>
      <div className={styles.left}>
        {[...days.entries()].map(([key, rs]) => (
          <div key={key}>
            <div className={styles.group}>{dayLabel(key)}</div>
            {rs.map((r) => {
              const c = outcomeChip(r);
              const gotTo = r.stops.filter((s) => s.state === "reached").length;
              return (
                <button key={r.id} className={`${styles.item} ${r.id === run?.id ? styles.on : ""}`} onClick={() => setSelId(r.id)}>
                  <div className={styles.itemTitle}>{hhmm(r.started)} <small>{r.name}{r.trial ? `・${t("patrol.trialTag")}` : ""}</small></div>
                  {r.outcome !== "skipped" && r.outcome !== "missed" && (
                    <div className={styles.itemSub}>{t("patrol.records.reached", { a: gotTo, b: r.stops.length })}</div>
                  )}
                  <span className={`${styles.chip} ${c.tone}`}>
                    {t(c.key, { n: c.n ?? 0 })}{r.reason ? `：${note(r.reason)}` : ""}
                  </span>
                </button>
              );
            })}
          </div>
        ))}
        {!pd.runs.length && <p className={styles.empty}>{t("patrol.records.none")}</p>}
      </div>

      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} />
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        <div style={{ height: 12 }} />
      </div>

      <div className={styles.right}>
        {run && (
          <>
            <div>
              <div style={{ fontSize: 17, fontWeight: 600 }}>{run.name}{run.trial ? `・${t("patrol.trialTag")}` : ""}</div>
              <div className={styles.hint} style={{ marginTop: 4 }}>
                {t("patrol.records.summary", {
                  when: `${dayLabel(run.id.slice(0, 8))} ${hhmm(run.started)}${run.ended ? `–${hhmm(run.ended)}` : ""}`,
                  dur: run.ended ? mss(run.ended - run.started) : "…", m: run.distance.toFixed(1),
                })}
              </div>
              {run.trial && run.outcome === "completed" && run.docked && <div className={styles.hint} style={{ color: "var(--go)", marginTop: 6 }}>{t("patrol.records.trialPassed")}</div>}
              {run.trial && run.outcome !== "completed" && run.outcome !== "running" && <div className={styles.warnText} style={{ marginTop: 6 }}>⚠︎ {t("patrol.records.trialFailed")}</div>}
              {!run.docked && run.ended && run.outcome !== "skipped" && run.outcome !== "missed" && (
                <div className={styles.warnText} style={{ marginTop: 6 }}>⚠︎ {t("patrol.records.notDocked")}</div>
              )}
            </div>
            {run.stops.length > 0 && run.outcome !== "skipped" && run.outcome !== "missed" && (
              <>
                <div className={styles.secHead}><span>{t("patrol.stops")}</span><span>{t("patrol.records.reached", { a: reached, b: run.stops.length })}</span></div>
                <div className={styles.card}>
                  {run.stops.map((s, i) => (
                    <div key={s.id} className={styles.row}>
                      <span className={`${styles.num} ${s.state === "reached" ? styles.ok : s.state === "skipped" ? styles.bad : ""}`}>
                        {s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : i + 1}
                      </span>
                      <div className={styles.main}>
                        <div className={styles.name}>{i + 1} {s.name}</div>
                        {s.note && <div className={styles.sub}>{s.note}</div>}
                        <div className={`${styles.sub} ${s.state === "skipped" ? styles.bad : ""}`}>
                          {s.state === "skipped" ? note(s.reason) : s.at ? t("patrol.records.at", { time: hhmmss(s.at) }) : ""}
                        </div>
                      </div>
                      <div className={styles.thumbs}>
                        {s.photos.map((p) => (
                          <button key={p} className={styles.thumb} onClick={() => setBig({ src: api.patrolPhoto(run.id, p), caption: `${i + 1} ${s.name}` })}>
                            <img src={api.patrolPhoto(run.id, p)} alt={`${s.name} ${p}`} loading="lazy" />
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
            <div className={styles.foot} style={{ borderTop: "none", paddingTop: 0 }}>
              <span className={styles.hint}>{t("patrol.records.photosLocal")}</span>
            </div>
          </>
        )}
      </div>
      {big && (
        <div className={styles.light} onClick={() => setBig(null)} role="dialog">
          <div><img src={big.src} alt={big.caption} /><p>{big.caption}</p></div>
        </div>
      )}
    </div>
  );
}
