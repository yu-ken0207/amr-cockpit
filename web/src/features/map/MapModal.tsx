import { useEffect, useRef, useState } from "react";
import type { Vec2, Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { liveStops } from "../patrol/PatrolModal";
import { usePatrol } from "../patrol/patrolState";
import { useMapState, useRouteSummary } from "./mapState";
import { useRecordOnly } from "../../state/zones";
import { useMapCanvas } from "./useMapCanvas";
import { GRIP_PX, gripAt, gripCursor, normalized, resized, sameZone, zoneAt, type Grip } from "./zoneEdit";
import styles from "./map.module.css";

const cm = (v: number) => Math.round(v * 100) / 100;

/** Full map: scroll to zoom, drag to pan, click to drop a pin, draw keep-out zones, click one to resize or delete it. */
export function MapModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { map, locations, shelves } = useStatic();
  const { routes } = usePatrol();
  const ms = useMapState();
  const summary = useRouteSummary();
  const canNavigate = useFeature("navigation");
  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<Omit<Zone, "id"> | null>(null);
  // record-only areas: what patrols find changed in them is written down, never alerted
  const record = useRecordOnly();
  const [drawRecord, setDrawRecord] = useState(false);
  const [recordDraft, setRecordDraft] = useState<Omit<Zone, "id"> | null>(null);
  const [recordSel, setRecordSel] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  // a resize under way: the zone as it is now, the grip held, and where on the grip the pointer took it
  const [edit, setEdit] = useState<{ zone: Zone; grip: Grip; offset: Vec2 } | null>(null);
  const [hoverCursor, setHoverCursor] = useState<string | null>(null);

  const chosen = ms.zones.find((z) => z.id === selected) ?? null;
  useEffect(() => { if (selected && !chosen) setSelected(null); }, [selected, chosen]); // deleted elsewhere
  const zones = edit ? ms.zones.map((z) => (z.id === edit.zone.id ? edit.zone : z)) : ms.zones;
  const shown = edit ? edit.zone : chosen && normalized(chosen);
  // A trial run holds for the zones it was driven with: once they change, a route's schedule waits for a new one.
  const onMap = routes.filter((r) => r.map_id === map?.map_id);
  const willWait = onMap.filter((r) => r.validated);
  const waiting = onMap.filter((r) => !r.validated && r.schedule.enabled);
  const trialNote = willWait.length ? t("map.zone.trialWarn", { names: willWait.map((r) => r.name).join(t("map.zone.sep")) })
    : waiting.length ? t("map.zone.trialWaiting", { names: waiting.map((r) => r.name).join(t("map.zone.sep")) }) : "";

  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones, draft, selected: shown, recordOnly: record.zones, recordDraft, trail: ms.trail, route: ms.route, locations, shelves,
      twin: state?.dry_run ? { pose: state.dry_run.pose, trail: state.dry_run.trail } : null,
      placesLeft: (state?.places_left ?? []).map((p) => ({ at: p.at, to: p.to, label: t("map.placeLeft", { name: p.id === "home" ? t("label.charger") : p.name }) })),
      pin: ms.pin, carrying: state?.status?.shelf,
      found: (state?.find?.found ?? []).flatMap((h) => (h.x != null && h.y != null ? [[h.x, h.y] as [number, number]] : [])),
      person: ((p) => (p ? [p.x, p.y] as [number, number] : null))(state?.follow?.target ?? state?.guide?.target),
      pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"), stops: liveStops(state?.patrol),
    } : null,
    onClick: (p) => {
      const hit = zoneAt(ms.zones, p);
      if (hit) { setSelected(hit.id); setRecordSel(null); return; } // a pin inside a zone could not be driven to anyway
      if (selected) { setSelected(null); return; }
      const quiet = zoneAt(record.zones, p);
      if (quiet) { setRecordSel(quiet.id); return; }
      if (recordSel) { setRecordSel(null); return; }
      if (!canNavigate) return;
      ms.setPin(p);
      toast(t("toast.pinDropped"));
    },
    onGrab: (p, view, px) => {
      if (drawing) {
        setDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
        return true;
      }
      if (drawRecord) {
        setRecordDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
        return true;
      }
      const hit = chosen && gripAt(chosen, view, px, GRIP_PX * (devicePixelRatio || 1));
      if (!hit) return false;
      setEdit({ zone: normalized(chosen), grip: hit.grip, offset: [hit.at[0] - p[0], hit.at[1] - p[1]] });
      return true;
    },
    onGrabMove: (p) => {
      setDraft((d) => d && { ...d, x2: p[0], y2: p[1] });
      setRecordDraft((d) => d && { ...d, x2: p[0], y2: p[1] });
      setEdit((e) => e && { ...e, zone: resized(e.zone, e.grip, [p[0] + e.offset[0], p[1] + e.offset[1]]) });
    },
    onGrabEnd: () => {
      if (draft && Math.abs(draft.x2 - draft.x1) > 0.1 && Math.abs(draft.y2 - draft.y1) > 0.1) ms.addZone(draft);
      setDraft(null);
      const r = recordDraft;
      if (r && Math.abs(r.x2 - r.x1) > 0.1 && Math.abs(r.y2 - r.y1) > 0.1) {
        void record.add({ x1: cm(r.x1), y1: cm(r.y1), x2: cm(r.x2), y2: cm(r.y2) })
          .then((ok) => toast(t(ok ? "toast.recordAdded" : "toast.zoneSaveFailed"), !ok));
      }
      setRecordDraft(null);
      if (edit && chosen && !sameZone(edit.zone, chosen)) {
        const z = edit.zone;
        ms.updateZone({ id: z.id, x1: cm(z.x1), y1: cm(z.y1), x2: cm(z.x2), y2: cm(z.y2) });
      }
      setEdit(null);
    },
    onHover: (p, view, px) => {
      const hit = !drawing && chosen ? gripAt(chosen, view, px, GRIP_PX * (devicePixelRatio || 1)) : null;
      setHoverCursor(hit ? gripCursor(hit.grip, view.rot) : !drawing && zoneAt(ms.zones, p) ? "pointer" : null);
    },
  });

  const remove = () => {
    if (!chosen) return;
    ms.removeZone(chosen.id);
    setSelected(null);
  };

  const onKey = useRef<(e: KeyboardEvent) => void>(() => {});
  onKey.current = (e) => {
    if (e.key === "Escape") {
      if (selected) setSelected(null);
      else onClose();
    } else if (e.key === "Delete" && chosen) {
      remove();
    }
  };
  useEffect(() => {
    const handle = (e: KeyboardEvent) => onKey.current(e);
    addEventListener("keydown", handle);
    return () => removeEventListener("keydown", handle);
  }, []);

  const follow = () => { if (state?.pose) mc.focus([state.pose[0], state.pose[1]], 3); };
  const removeRecord = () => {
    if (!recordSel) return;
    void record.remove(recordSel).then((ok) => toast(t(ok ? "toast.recordRemoved" : "toast.zoneSaveFailed"), !ok));
    setRecordSel(null);
  };
  const cursor = drawing || drawRecord ? "crosshair" : edit ? gripCursor(edit.grip, mc.view.current?.rot ?? 0)
    : mc.panning ? "grabbing" : hoverCursor ?? "pointer";

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("map.title")}>
        <header className={styles.header}>
          <h2>{t("map.title")}</h2>
          {canNavigate && (
            <>
              <span className={styles.summary}>{ms.pin && (ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…")}</span>
              <button className="btn primary" disabled={(!canAct && !ms.dry) || !ms.pin || !ms.route}
                onClick={() => { ms.goPin(); onClose(); }}>{t(ms.dry ? "dry.map.goPin" : "map.goPin")}</button>
              {ms.pin && <button className="btn" onClick={() => ms.setPin(null)}>{t("click.cancel")}</button>}
            </>
          )}
          <button className={`btn ${drawing ? "on" : ""}`}
            onClick={() => { setDrawing(!drawing); setDrawRecord(false); setSelected(null); }}>
            {t(drawing ? "map.drawing" : "map.drawZone")}
          </button>
          <button className={`btn ${drawRecord ? "on" : ""}`} title={t("map.record.hint")}
            onClick={() => { setDrawRecord(!drawRecord); setDrawing(false); setRecordSel(null); }}>
            {t(drawRecord ? "map.drawing" : "map.drawRecord")}
          </button>
          <button className="btn" onClick={ms.clearZones}>{t("map.clearZones")}</button>
          <button className="btn" onClick={ms.clearTrail}>{t("map.clearTrail")}</button>
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={styles.big}>
          <canvas ref={mc.canvas} style={{ cursor }} {...mc.handlers} />
          {chosen && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.zone.title")}>
              <span>{t("map.zone.hint")}</span>
              <button className="btn danger" onClick={remove}>{t("map.zone.delete")}</button>
              <button className="btn" onClick={() => setSelected(null)}>{t("map.zone.done")}</button>
            </div>
          )}
          {recordSel && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.drawRecord")}>
              <span>{t("map.record.hint")}</span>
              <button className="btn danger" onClick={removeRecord}>{t("map.zone.delete")}</button>
              <button className="btn" onClick={() => setRecordSel(null)}>{t("map.zone.done")}</button>
            </div>
          )}
          {(drawing || chosen) && trialNote && <p className={styles.mapNote} role="note">⚠︎ {trialNote}</p>}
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
