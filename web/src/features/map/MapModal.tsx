import { useEffect, useRef, useState, type PointerEvent, type WheelEvent } from "react";
import type { Vec2, Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState, useRouteSummary } from "./mapState";
import { fitPpm, makeView, mapCenter, type MapView } from "./mapView";
import { fitCanvas, paintMap } from "./paint";
import styles from "./map.module.css";

const DRAG_PX = 6; // moves shorter than this are clicks

/** Full map: scroll to zoom, drag to pan, click to drop a pin, draw keep-out zones. */
export function MapModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { map, locations, shelves } = useStatic();
  const ms = useMapState();
  const summary = useRouteSummary();
  const canNavigate = useFeature("navigation");
  const canvas = useRef<HTMLCanvasElement>(null);
  const viewRef = useRef<MapView | null>(null);
  const [cam, setCam] = useState<{ center: Vec2; scale: number } | null>(null); // scale: x the fitted size
  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<Omit<Zone, "id"> | null>(null);
  const gesture = useRef<{ x: number; y: number; center: Vec2; moved: boolean } | null>(null);

  useEffect(() => {
    if (map && !cam) setCam({ center: mapCenter(map), scale: 1 });
  }, [map, cam]);

  useEffect(() => {
    const c = canvas.current, g = c?.getContext("2d");
    if (!c || !g || !map || !ms.image || !cam) return;
    const dpr = fitCanvas(c);
    const view = makeView(c.width, c.height, fitPpm(map, c.width, c.height) * cam.scale, cam.center);
    viewRef.current = view;
    paintMap(g, view, {
      map, image: ms.image, zones: ms.zones, draft, trail: ms.trail, route: ms.route, locations, shelves, pin: ms.pin,
      pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    });
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const worldAt = (e: { clientX: number; clientY: number }): Vec2 | null => {
    const v = viewRef.current, c = canvas.current;
    if (!v || !c) return null;
    const r = c.getBoundingClientRect(), dpr = devicePixelRatio || 1;
    return v.toWorld((e.clientX - r.left) * dpr, (e.clientY - r.top) * dpr);
  };

  const zoomBy = (factor: number, at?: Vec2) => {
    if (!cam) return;
    const scale = Math.min(40, Math.max(0.5, cam.scale * factor));
    const k = cam.scale / scale; // keep the point under the cursor still
    const center: Vec2 = at ? [at[0] + (cam.center[0] - at[0]) * k, at[1] + (cam.center[1] - at[1]) * k] : cam.center;
    setCam({ center, scale });
  };

  const onWheel = (e: WheelEvent<HTMLCanvasElement>) => zoomBy(Math.exp(-e.deltaY * 0.0015), worldAt(e) ?? undefined);

  const onDown = (e: PointerEvent<HTMLCanvasElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = worldAt(e);
    if (!p || !cam) return;
    if (drawing) setDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
    else gesture.current = { x: e.clientX, y: e.clientY, center: cam.center, moved: false };
  };
  const onMove = (e: PointerEvent<HTMLCanvasElement>) => {
    if (draft) {
      const p = worldAt(e);
      if (p) setDraft({ ...draft, x2: p[0], y2: p[1] });
      return;
    }
    const gst = gesture.current, v = viewRef.current;
    if (!gst || !v || !cam) return;
    const dx = e.clientX - gst.x, dy = e.clientY - gst.y;
    if (!gst.moved && Math.hypot(dx, dy) < DRAG_PX) return;
    gst.moved = true;
    const dpr = devicePixelRatio || 1;
    setCam({ ...cam, center: [gst.center[0] - (dx * dpr) / v.ppm, gst.center[1] + (dy * dpr) / v.ppm] });
  };
  const onUp = (e: PointerEvent<HTMLCanvasElement>) => {
    if (draft) {
      if (Math.abs(draft.x2 - draft.x1) > 0.1 && Math.abs(draft.y2 - draft.y1) > 0.1) ms.addZone(draft);
      setDraft(null);
      return;
    }
    const gst = gesture.current;
    gesture.current = null;
    if (gst && !gst.moved && canNavigate) {
      ms.setPin(worldAt(e));
      toast(t("toast.pinDropped"));
    }
  };

  const follow = () => { if (state?.pose && cam) setCam({ center: [state.pose[0], state.pose[1]], scale: Math.max(cam.scale, 3) }); };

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
          <canvas ref={canvas} style={{ cursor: drawing ? "crosshair" : gesture.current?.moved ? "grabbing" : "pointer" }}
            onWheel={onWheel} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} />
          <div className={styles.zoomBar}>
            <button className={styles.tool} title={t("map.zoomIn")} aria-label={t("map.zoomIn")} onClick={() => zoomBy(1.5)}>+</button>
            <button className={styles.tool} title={t("map.zoomOut")} aria-label={t("map.zoomOut")} onClick={() => zoomBy(1 / 1.5)}>−</button>
            <button className={styles.tool} title={t("map.fit")} aria-label={t("map.fit")}
              onClick={() => map && setCam({ center: mapCenter(map), scale: 1 })}>⤢</button>
            <button className={styles.tool} title={t("map.follow")} aria-label={t("map.follow")} onClick={follow}>◎</button>
          </div>
        </div>
        <p className={styles.tip}>{t("map.tip")}</p>
      </div>
    </div>
  );
}
