import { useEffect, useState } from "react";
import type { PatrolLive } from "../../api/protocol";
import { useI18n } from "../../i18n";
import type { PaintStop } from "../map/paint";
import { usePatrol } from "./patrolState";
import { CapturePage } from "./CapturePage";
import { HistoryPage } from "./HistoryPage";
import { RecordsPage } from "./RecordsPage";
import { RoutesPage } from "./RoutesPage";
import { SettingsPage } from "./SettingsPage";
import { Sim2RealPage } from "./Sim2RealPage";
import { TwinSyncPage } from "./TwinSyncPage";
import styles from "./patrol.module.css";

/** Patrol: routes (stops, options, schedule), the records of past runs, and what patrols watch for. */
export function PatrolModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const pd = usePatrol();
  const [tab, setTab] = useState<"routes" | "records" | "history" | "settings" | "capture" | "sim2real" | "sync">("routes");
  const { reload } = pd;

  useEffect(reload, [reload]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !(e.target as HTMLElement).closest("input, select, textarea")) onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("patrol.title")}>
        <header className={styles.head}>
          <h2>{t("patrol.title")}</h2>
          <div className={styles.seg} role="tablist">
            <button role="tab" aria-selected={tab === "routes"} className={tab === "routes" ? styles.on : ""}
              onClick={() => setTab("routes")}>{t("patrol.tab.routes")}</button>
            <button role="tab" aria-selected={tab === "records"} className={tab === "records" ? styles.on : ""}
              onClick={() => setTab("records")}>
              {t("patrol.tab.records")}{pd.unseen && tab !== "records" && <span className={styles.dot} />}
            </button>
            <button role="tab" aria-selected={tab === "history"} className={tab === "history" ? styles.on : ""}
              onClick={() => setTab("history")}>{t("patrol.tab.history")}</button>
            <button role="tab" aria-selected={tab === "settings"} className={tab === "settings" ? styles.on : ""}
              onClick={() => setTab("settings")}>{t("patrol.tab.settings")}</button>
            <button role="tab" aria-selected={tab === "capture"} className={tab === "capture" ? styles.on : ""}
              onClick={() => setTab("capture")}>{t("patrol.tab.capture")}</button>
            <button role="tab" aria-selected={tab === "sim2real"} className={tab === "sim2real" ? styles.on : ""}
              onClick={() => setTab("sim2real")}>{t("patrol.tab.sim2real")}</button>
            <button role="tab" aria-selected={tab === "sync"} className={tab === "sync" ? styles.on : ""}
              onClick={() => setTab("sync")}>{t("patrol.tab.sync")}</button>
          </div>
          <div className={styles.spacer} />
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        {tab === "routes" ? <RoutesPage onStarted={onClose} /> : tab === "records" ? <RecordsPage />
          : tab === "history" ? <HistoryPage /> : tab === "capture" ? <CapturePage /> : tab === "sim2real" ? <Sim2RealPage /> : tab === "sync" ? <TwinSyncPage /> : <SettingsPage />}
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
    color: s.state === "reached" ? "#30d158" : s.state === "skipped" ? "#ff453a" : i === p.index ? "#0a84ff" : "#8e8e93",
  }));
}
