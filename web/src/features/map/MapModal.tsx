import { useEffect, useState } from "react";
import type { Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { liveStops } from "../patrol/PatrolModal";
import { useMapState, useRouteSummary } from "./mapState";
import { useMapCanvas } from "./useMapCanvas";
import styles from "./map.module.css";

/** Full map: scroll to zoom, drag to pan, click to drop a pin, draw keep-out zones. */
export function MapModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { map, locations, shelves } = useStatic();
  const ms = useMapState();
  const summary = useRouteSummary();
  const canNavigate = useFeature("navigation");
  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<Omit<Zone, "id"> | null>(null);
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, draft, trail: ms.trail, route: ms.route, locations, shelves, pin: ms.pin,
      carrying: state?.status?.shelf,
      pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"), stops: liveStops(state?.patrol),
    } : null,
    onClick: (p) => {
      if (!canNavigate) return;
      ms.setPin(p);
      toast(t("toast.pinDropped"));
    },
    onGrab: (p) => {
      if (!drawing) return false;
      setDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
      return true;
    },
    onGrabMove: (p) => setDraft((d) => d && { ...d, x2: p[0], y2: p[1] }),
    onGrabEnd: () => {
      if (draft && Math.abs(draft.x2 - draft.x1) > 0.1 && Math.abs(draft.y2 - draft.y1) > 0.1) ms.addZone(draft);
      setDraft(null);
    },
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const follow = () => { if (state?.pose) mc.focus([state.pose[0], state.pose[1]], 3); };

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("map.title")}>
        <header className={styles.header}>
          <h2>{t("map.title")}</h2>
          {canNavigate && (
            <>
              <span className={styles.summary}>{ms.pin && (ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…")}</span>
              <button className="btn primary" disabled={!canAct || !ms.pin || !ms.route}
                onClick={() => { ms.goPin(); onClose(); }}>{t("map.goPin")}</button>
              {ms.pin && <button className="btn" onClick={() => ms.setPin(null)}>{t("click.cancel")}</button>}
            </>
          )}
          <button className={`btn ${drawing ? "on" : ""}`} onClick={() => setDrawing(!drawing)}>{t(drawing ? "map.drawing" : "map.drawZone")}</button>
          <button className="btn" onClick={ms.clearZones}>{t("map.clearZones")}</button>
          <button className="btn" onClick={ms.clearTrail}>{t("map.clearTrail")}</button>
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={styles.big}>
          <canvas ref={mc.canvas} style={{ cursor: drawing ? "crosshair" : mc.panning ? "grabbing" : "pointer" }} {...mc.handlers} />
          <div className={styles.zoomBar}>
            <button className={styles.tool} title={t("map.zoomIn")} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={styles.tool} title={t("map.zoomOut")} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={styles.tool} title={t("map.fit")} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
            <button className={styles.tool} title={t("map.follow")} aria-label={t("map.follow")} onClick={follow}>◎</button>
          </div>
        </div>
        <p className={styles.tip}>{t("map.tip")}</p>
      </div>
    </div>
  );
}
