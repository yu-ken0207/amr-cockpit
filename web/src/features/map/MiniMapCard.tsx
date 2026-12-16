import { guardLayers } from "../guard/GuardPanel";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { isCharging, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { springStep, type Spring } from "../../ui/spring";
import { liveStops } from "../patrol/PatrolModal";
import { useMapState, useRouteSummary } from "./mapState";
import { angleDiff, makeView } from "./mapView";
import { fitCanvas, paintMap } from "./paint";
import styles from "./map.module.css";

const BASE_PPM = 14; // CSS pixels per meter when standing still
const DRIVING_ZOOM = 2.2; // zoom in this much while moving
const STILL_MS = 2000; // stay zoomed in this long after stopping
const PREFS_KEY = "amr_cockpit_minimap";

function loadPrefs(): { zoom: number; headingUp: boolean } {
  try {
    const p = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as { zoom?: number; headingUp?: boolean };
    return { zoom: p.zoom ?? 1, headingUp: p.headingUp ?? true };
  } catch {
    return { zoom: 1, headingUp: true };
  }
}

/** Bottom-left map that follows the robot like car navigation, plus destinations and dock buttons. */
/** The mini map, and going to a saved place; `compact` (a phone): the map alone, plus leaving the dock. */
export function MiniMapCard({ onOpen, compact = false }: { onOpen: () => void; compact?: boolean }) {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { map, locations, shelves } = useStatic();
  const ms = useMapState();
  const summary = useRouteSummary();
  const canNavigate = useFeature("navigation");
  const canDock = useFeature("docking");
  const canRetrace = useFeature("retrace_dock");
  const canvas = useRef<HTMLCanvasElement>(null);
  const [prefs, setPrefs] = useState(loadPrefs);
  const live = useRef({ state, ms, prefs });
  live.current = { state, ms, prefs };

  const savePrefs = (p: typeof prefs) => {
    setPrefs(p);
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(p)); } catch { /* storage blocked */ }
  };

  useEffect(() => {
    if (!map) return;
    let frame = 0, last = performance.now(), movedAt = 0;
    let ppm: Spring = { value: BASE_PPM, velocity: 0 }, rot: Spring = { value: 0, velocity: 0 };
    const font = getComputedStyle(document.body).fontFamily;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const c = canvas.current, g = c?.getContext("2d");
      const { state: s, ms: m, prefs: p } = live.current;
      if (!c || !g || !m.image || !s?.pose) return;
      const dt = (now - last) / 1000;
      last = now;
      const odom = s.odom;
      if (odom && (Math.abs(odom.v) > 0.03 || Math.abs(odom.w) > 0.1)) movedAt = now;
      const pose = robotPose.step(now, s.pose, odom);
      const zoomTarget = BASE_PPM * p.zoom * (now - movedAt < STILL_MS ? DRIVING_ZOOM : 1);
      ppm = springStep(ppm, zoomTarget, dt, 0.8);
      const rotTarget = p.headingUp ? Math.PI / 2 - pose[2] : 0;
      rot = springStep(rot, rot.value + angleDiff(rotTarget, rot.value), dt, 0.5); // turn the short way round
      const dpr = fitCanvas(c);
      const view = makeView(c.width, c.height, ppm.value * dpr, [pose[0], pose[1]], rot.value);
      paintMap(g, view, {
        map, image: m.image, zones: m.zones, trail: m.trail, route: m.route, locations, shelves, pin: m.pin,
        twin: s.dry_run ? { pose: s.dry_run.pose, trail: s.dry_run.trail } : null,
        placesLeft: s.places_left.map((p) => ({ at: p.at, to: p.to, label: "" })),
        carrying: s.status?.shelf, pose, labels: false, dpr, font, homeLabel: "",
        stops: [...liveStops(s.patrol), ...guardLayers(s.guard ?? null).stops], marks: guardLayers(s.guard ?? null).marks,
        found: (s?.find?.found ?? []).flatMap((h) => (h.x != null && h.y != null ? [[h.x, h.y] as [number, number]] : [])),
        person: ((p) => (p ? [p.x, p.y] as [number, number] : null))(s.follow?.target ?? s.guide?.target) ?? s.guard?.target ?? null,
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [map, locations, shelves]);

  const tp = state?.teleop;
  const charging = isCharging(state?.status?.power);
  return (
    <div className={`glass ${styles.card} ${compact ? styles.compact : ""}`}>
      <div className={styles.miniWrap}>
        <button className={styles.mini} onClick={onOpen} title={t("map.open")} aria-label={t("map.open")}>
          <canvas ref={canvas} />
        </button>
        {!compact && <div className={styles.tools}>
          <button className={styles.tool} title={t("map.zoomIn")} aria-label={t("map.zoomIn")}
            onClick={() => savePrefs({ ...prefs, zoom: Math.min(4, prefs.zoom * 1.4) })}>+</button>
          <button className={styles.tool} title={t("map.zoomOut")} aria-label={t("map.zoomOut")}
            onClick={() => savePrefs({ ...prefs, zoom: Math.max(0.3, prefs.zoom / 1.4) })}>−</button>
          <button className={styles.tool} title={t(prefs.headingUp ? "map.headingUp" : "map.northUp")}
            aria-label={t(prefs.headingUp ? "map.headingUp" : "map.northUp")}
            onClick={() => savePrefs({ ...prefs, headingUp: !prefs.headingUp })}>{prefs.headingUp ? "▲" : "N"}</button>
        </div>}
      </div>
      {canNavigate && !compact && (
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
      )}
      {canDock && charging && !tp?.retrace.active && (
        <button className="btn go" disabled={!canAct} data-tip="depart"
          onClick={() => { if (link.act({ t: "depart" })) toast(t("toast.depart")); }}>{t("map.depart")}</button>
      )}
      {canRetrace && tp && (tp.retrace.ready || tp.retrace.active) && (
        <button className="btn" disabled={!canAct} onClick={() => link.act({ t: tp.retrace.active ? "cancel_retrace" : "retrace" })}>
          {t(tp.retrace.active ? "map.retrace.cancel" : "map.retrace")}
        </button>
      )}
    </div>
  );
}
