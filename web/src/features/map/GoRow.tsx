import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { isCharging, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useMapState, useRouteSummary } from "./mapState";
import styles from "./map.module.css";

/** Going to a saved place or the dock, trying it on the twin first, and how far what is picked is. */
export function GoRow() {
  const { t } = useI18n();
  const { canAct } = useRobot();
  const { locations } = useStatic();
  const ms = useMapState();
  const summary = useRouteSummary();
  const canDock = useFeature("docking");
  if (!useFeature("navigation")) return null;
  return (
    <>
      <div className="row">
        <select className="field" value={ms.dest} onChange={(e) => ms.setDest(e.target.value)} aria-label={t("map.choose")}>
          <option value="">{t("map.choose")}</option>
          {locations.filter((l) => l.id !== "home").map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
        <button className="btn primary" disabled={(!canAct && !ms.dry) || !ms.dest} onClick={ms.goDest}>{t(ms.dry ? "dry.map.go" : "map.go")}</button>
        {canDock && <button className="btn" disabled={!canAct && !ms.dry} title={t("map.home.hint")} onClick={ms.goHome}>{t(ms.dry ? "dry.map.home" : "map.home")}</button>}
      </div>
      {ms.canDry && (
        <label className={styles.dryToggle} title={t("dry.toggle.hint")}>
          <input type="checkbox" checked={ms.dry} onChange={(e) => ms.setDry(e.target.checked)} />
          {t("dry.toggle")}
        </label>
      )}
      {!ms.nav && ms.preview && (
        <div className={styles.summaryRow}>
          <span className={styles.summary}>{ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…"}</span>
          {ms.pin && (
            <button className={styles.clear} title={t("click.cancel")} aria-label={t("click.cancel")}
              onClick={() => ms.setPin(null)}>✕</button>
          )}
        </div>
      )}
    </>
  );
}

const LEAVING_MS = 15_000; // the button says it is leaving no longer than this

/** Leaving the dock, or going back to it the way the robot came: one button at a time, so the row keeps its place. */
export function DockButtons() {
  const { t } = useI18n();
  const link = useLink();
  const { state, canAct } = useRobot();
  const canDock = useFeature("docking");
  const canRetrace = useFeature("retrace_dock");
  const tp = state?.teleop;
  const charging = isCharging(state?.status?.power);
  const [leaving, setLeaving] = useState(false);
  useEffect(() => {
    if (!leaving) return;
    if (!charging) { setLeaving(false); return; }
    const timer = setTimeout(() => setLeaving(false), LEAVING_MS);
    const off = link.onResult((m) => { if (m.what === "depart" && !m.ok) setLeaving(false); });
    return () => { clearTimeout(timer); off(); };
  }, [leaving, charging, link]);
  const depart = canDock && charging && !tp?.retrace.active;
  return (
    <>
      {depart && (
        <button className="btn go" disabled={!canAct || leaving} data-tip="depart"
          onClick={() => setLeaving(link.act({ t: "depart" }))}>{t(leaving ? "map.departing" : "map.depart")}</button>
      )}
      {!depart && canRetrace && tp && (tp.retrace.ready || tp.retrace.active) && (
        <button className="btn" disabled={!canAct} onClick={() => link.act({ t: tp.retrace.active ? "cancel_retrace" : "retrace" })}>
          {t(tp.retrace.active ? "map.retrace.cancel" : "map.retrace")}
        </button>
      )}
    </>
  );
}
