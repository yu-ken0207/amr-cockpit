import { useEffect, useState } from "react";
import type { PatrolLive } from "../../api/protocol";
import { useI18n } from "../../i18n";
import type { PaintStop } from "../map/paint";
import { usePatrol } from "./patrolState";
import { CapturePage } from "./CapturePage";
import { HistoryPage } from "./HistoryPage";
import { RecordsPage } from "./RecordsPage";
import { RoutesPage } from "./RoutesPage";
import { Sim2RealPage } from "./Sim2RealPage";
import { TwinSyncPage } from "./TwinSyncPage";
import styles from "./patrol.module.css";

const MAIN = ["routes", "records", "history"] as const;
const MORE = ["capture", "sim2real", "sync"] as const; // used now and then: under "More"
export type Tab = (typeof MAIN)[number] | (typeof MORE)[number];

/** Patrol: routes (stops, options, schedule), the records of past runs and the stops over time; under "More",
 *  capturing a place for a twin and comparing with it. What patrols watch for is in Settings. `record`: the one to
 *  open the records (or the captures) on. */
export function PatrolModal({ onClose, start = "routes", record = null }: { onClose: () => void; start?: Tab; record?: string | null }) {
  const { t } = useI18n();
  const pd = usePatrol();
  const [tab, setTab] = useState<Tab>(start);
  const [more, setMore] = useState(false);
  const { reload } = pd;

  useEffect(reload, [reload]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || (e.target as HTMLElement).closest("input, select, textarea")) return;
      if (more) setMore(false); else onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose, more]);
  const inMore = (MORE as readonly string[]).includes(tab);
  const go = (to: Tab) => { setTab(to); setMore(false); };

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("patrol.title")}>
        <header className={styles.head}>
          <h2>{t("patrol.title")}</h2>
          <div className={styles.seg} role="tablist">
            {MAIN.map((k) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? styles.on : ""} onClick={() => go(k)}>
                {t(`patrol.tab.${k}`)}{k === "records" && pd.unseen && tab !== "records" && <span className={styles.fresh}>{t("nav.new")}</span>}
              </button>
            ))}
            <span className={styles.moreAnchor}>
              <button role="tab" aria-selected={inMore} aria-expanded={more} className={`${styles.moreTab} ${inMore ? styles.on : ""}`}
                onClick={() => setMore(!more)}>
                {inMore ? t(`patrol.tab.${tab}`) : t("patrol.tab.more")} ▾
              </button>
              {more && (
                <>
                  <div className={styles.moreShade} onPointerDown={() => setMore(false)} />
                  <div className={styles.moreMenu} role="menu">
                    {MORE.map((k) => (
                      <button key={k} role="menuitem" className={tab === k ? styles.on : ""} onClick={() => go(k)}>
                        <b>{t(`patrol.tab.${k}`)}</b><span>{t(`patrol.tab.${k}.hint`)}</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </span>
          </div>
          <div className={styles.spacer} />
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        {tab === "routes" ? <RoutesPage onStarted={onClose} /> : tab === "records" ? <RecordsPage start={record} />
          : tab === "history" ? <HistoryPage /> : tab === "capture" ? <CapturePage start={record} /> : tab === "sim2real" ? <Sim2RealPage /> : <TwinSyncPage />}
      </div>
    </div>
  );
}

/** The stops of the run being driven, for the maps of the driving view. */
export function liveStops(p: PatrolLive | null | undefined): PaintStop[] {
  if (!p) return [];
  return p.stops.map((s, i) => ({
    x: s.x, y: s.y,
    text: s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : String(i + 1),
    color: s.state === "reached" ? "#1f9d47" : s.state === "skipped" ? "#ff453a" : i === p.index ? "#3aa0d8" : "#8e8e93",
  }));
}
