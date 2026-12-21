import { useEffect, useRef, useState } from "react";
import type { KeepOut, Rect, Vec2 } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useLayout } from "../../ui/useLayout";
import { guardLayers } from "../guard/GuardPanel";
import { liveStops } from "../patrol/PatrolModal";
import { usePatrol } from "../patrol/patrolState";
import { useMapState, useRouteSummary } from "./mapState";
import { api } from "../../api/rest";
import { useRecordOnly, useSentryAreas, useSentryRange } from "../../state/zones";
import { useMapCanvas } from "./useMapCanvas";
import { GRIP_PX, gripAt, gripCursor, normalized, resized, sameZone, zoneAt, type Grip } from "./zoneEdit";
import styles from "./map.module.css";

const cm = (v: number) => Math.round(v * 100) / 100;
type DrawKind = "zone" | "record" | "priority" | "range";
const HELP_SEEN = "amr_cockpit_map_help_seen";

/** True only the first time the map is opened in this browser. */
function firstLook(): boolean {
  try {
    if (localStorage.getItem(HELP_SEEN)) return false;
    localStorage.setItem(HELP_SEEN, "1");
  } catch { /* storage blocked: show it */ }
  return true;
}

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
  const canDock = useFeature("docking");  // on a phone the map card is too small for it: going home is here
  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<Rect | null>(null);
  // record-only areas: what patrols find changed in them is written down, never alerted
  const record = useRecordOnly();
  const [drawRecord, setDrawRecord] = useState(false);
  const [recordDraft, setRecordDraft] = useState<Rect | null>(null);
  const [recordSel, setRecordSel] = useState<string | null>(null);
  // the sentry's priority areas: their points seen at least every so many minutes (sentry.py)
  const prio = useSentryAreas();
  const [drawPrio, setDrawPrio] = useState(false);
  const [prioDraft, setPrioDraft] = useState<Rect | null>(null);
  const [prioSel, setPrioSel] = useState<string | null>(null);
  const [prioEdit, setPrioEdit] = useState({ name: "", every: 10 });
  const [sentryPoints, setSentryPoints] = useState<Vec2[]>([]);
  // the sentry's range: it walks only inside it (none: the whole map); drawn and changed only in its own mode
  const range = useSentryRange();
  const [drawRange, setDrawRange] = useState(false);
  const [rangeDraft, setRangeDraft] = useState<Rect | null>(null);
  const shownRange = rangeDraft ?? range.zones[0] ?? null;
  const prioArea = prio.zones.find((a) => a.id === prioSel) ?? null;
  useEffect(() => { if (prioArea) setPrioEdit({ name: prioArea.name, every: prioArea.every_min }); }, [prioArea]);
  useEffect(() => { // where the sentry turns round, while priority areas are drawn or one is open
    if (drawPrio || prioSel || drawRange) void api.sentryPoints().then((p) => setSentryPoints(p?.points ?? []));
  }, [drawPrio, prioSel, drawRange, ms.zones, range.zones]);
  const [selected, setSelected] = useState<string | null>(null);
  // a resize under way: the zone as it is now, the grip held, and where on the grip the pointer took it
  const [edit, setEdit] = useState<{ zone: KeepOut; grip: Grip; offset: Vec2 } | null>(null);
  const [hoverCursor, setHoverCursor] = useState<string | null>(null);

  const { compact } = useLayout(); // a phone: "go to pin" only once there is a pin
  const [drawMenu, setDrawMenu] = useState(false);
  const [help, setHelp] = useState(firstLook); // the first time the map is opened, how it works shows by itself
  const kind: DrawKind | null = drawing ? "zone" : drawRecord ? "record" : drawPrio ? "priority" : drawRange ? "range" : null;
  const kinds: DrawKind[] = canNavigate ? ["zone", "record", "priority", "range"] : ["zone", "record"];
  const startDraw = (k: DrawKind | null) => {
    setDrawing(k === "zone"); setDrawRecord(k === "record"); setDrawPrio(k === "priority"); setDrawRange(k === "range");
    setSelected(null); setRecordSel(null); setPrioSel(null); setDrawMenu(false);
  };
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
      priority: prio.zones.map((a) => ({ zone: a, label: t("map.priority.label", { name: a.name || t("sentry.title"), n: a.every_min }) })),
      priorityDraft: prioDraft, sentryPoints: drawPrio || prioSel || drawRange ? sentryPoints : [],
      sentryRange: shownRange ? { zone: shownRange, label: t("map.range.label"), strong: drawRange } : null,
      twin: state?.dry_run ? { pose: state.dry_run.pose, trail: state.dry_run.trail } : null,
      placesLeft: (state?.places_left ?? []).map((p) => ({ at: p.at, to: p.to, label: t("map.placeLeft", { name: p.id === "home" ? t("label.charger") : p.name }) })),
      pin: ms.pin, carrying: state?.status?.shelf,
      found: (state?.find?.found ?? []).flatMap((h) => (h.x != null && h.y != null ? [[h.x, h.y] as [number, number]] : [])),
      person: ((p) => (p ? [p.x, p.y] as [number, number] : null))(state?.follow?.target ?? state?.guide?.target)
        ?? state?.guard?.target ?? null,
      marks: guardLayers(state?.guard ?? null).marks,
      pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
      stops: [...liveStops(state?.patrol), ...guardLayers(state?.guard ?? null).stops],
    } : null,
    onClick: (p) => {
      const hit = zoneAt(ms.zones, p);
      if (hit) { setSelected(hit.id); setRecordSel(null); return; } // a pin inside a zone could not be driven to anyway
      if (selected) { setSelected(null); return; }
      const quiet = zoneAt(record.zones, p);
      if (quiet) { setRecordSel(quiet.id); setPrioSel(null); return; }
      if (recordSel) { setRecordSel(null); return; }
      const area = zoneAt(prio.zones, p);
      if (area) { setPrioSel(area.id); return; }
      if (prioSel) { setPrioSel(null); return; }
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
      if (drawPrio) {
        setPrioDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
        return true;
      }
      if (drawRange) {
        setRangeDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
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
      setPrioDraft((d) => d && { ...d, x2: p[0], y2: p[1] });
      setRangeDraft((d) => d && { ...d, x2: p[0], y2: p[1] });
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
      const a = prioDraft;
      if (a && Math.abs(a.x2 - a.x1) > 0.1 && Math.abs(a.y2 - a.y1) > 0.1) {
        void prio.add({ x1: cm(a.x1), y1: cm(a.y1), x2: cm(a.x2), y2: cm(a.y2), every_min: 10, name: "" })
          .then((ok) => toast(t(ok ? "toast.priorityAdded" : "toast.zoneSaveFailed"), !ok));
      }
      setPrioDraft(null);
      const rd = rangeDraft;
      if (rd && Math.abs(rd.x2 - rd.x1) > 0.5 && Math.abs(rd.y2 - rd.y1) > 0.5) {
        void range.add({ x1: cm(rd.x1), y1: cm(rd.y1), x2: cm(rd.x2), y2: cm(rd.y2) }) // the server keeps the last one
          .then((ok) => toast(t(ok ? "toast.rangeSet" : "toast.zoneSaveFailed"), !ok));
      }
      setRangeDraft(null);
      if (edit && chosen && !sameZone(edit.zone, chosen)) {
        const z = edit.zone;
        ms.updateZone({ ...z, x1: cm(z.x1), y1: cm(z.y1), x2: cm(z.x2), y2: cm(z.y2) });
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
  const removePrio = () => {
    if (!prioSel) return;
    void prio.remove(prioSel).then((ok) => toast(t(ok ? "toast.priorityRemoved" : "toast.zoneSaveFailed"), !ok));
    setPrioSel(null);
  };
  const savePrio = () => {
    if (prioArea) {
      const every = Math.min(240, Math.max(2, Math.round(prioEdit.every) || 10));
      void prio.update({ ...prioArea, name: prioEdit.name.trim().slice(0, 40), every_min: every })
        .then((ok) => { if (!ok) toast(t("toast.zoneSaveFailed"), true); });
    }
    setPrioSel(null);
  };
  const removeRange = () => {
    void range.clear().then((ok) => toast(t(ok ? "toast.rangeRemoved" : "toast.zoneSaveFailed"), !ok));
  };
  const cursor = drawing || drawRecord || drawPrio || drawRange ? "crosshair" : edit ? gripCursor(edit.grip, mc.view.current?.rot ?? 0)
    : mc.panning ? "grabbing" : hoverCursor ?? "pointer";

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("map.title")}>
        <header className={styles.header}>
          <h2>{t("map.title")}</h2>
          {canNavigate && (
            <>
              <span className={styles.summary}>{ms.pin && (ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…")}</span>
              {(ms.pin || !compact) && (
                <button className="btn primary" disabled={(!canAct && !ms.dry) || !ms.pin || !ms.route}
                  onClick={() => { ms.goPin(); onClose(); }}>{t(ms.dry ? "dry.map.goPin" : "map.goPin")}</button>
              )}
              {ms.pin && <button className="btn" onClick={() => ms.setPin(null)}>{t("click.cancel")}</button>}
              {canDock && !ms.pin && (
                <button className="btn" disabled={!canAct && !ms.dry} title={t("map.home.hint")}
                  onClick={() => { ms.goHome(); onClose(); }}>{t(ms.dry ? "dry.map.home" : "map.home")}</button>
              )}
            </>
          )}
          {kind ? (
            <button className="btn on" onClick={() => startDraw(null)}>
              {t("map.drawingKind", { kind: t(`map.kind.${kind}`) })} ✕
            </button>
          ) : (
            <span className={styles.anchor}>
              <button className={`btn ${styles.opener}`} aria-expanded={drawMenu} onClick={() => setDrawMenu(!drawMenu)}>{t("map.draw")} ▾</button>
              {drawMenu && (
                <>
                  <div className={styles.menuShade} onPointerDown={() => setDrawMenu(false)} />
                  <div className={styles.menu} role="menu">
                    {kinds.map((k) => (
                      <button key={k} role="menuitem" onClick={() => startDraw(k)}>
                        <b>{t(`map.kind.${k}`)}</b><span>{t(`map.kind.${k}.hint`)}</span>
                      </button>
                    ))}
                    <hr />
                    <button role="menuitem" disabled={!ms.zones.length} onClick={() => { setDrawMenu(false); ms.clearZones(); }}>
                      <b className={styles.danger}>{t("map.clearZones")}</b>
                    </button>
                    <button role="menuitem" disabled={!ms.trail.length} onClick={() => { setDrawMenu(false); ms.clearTrail(); }}>
                      <b className={styles.danger}>{t("map.clearTrail")}</b>
                    </button>
                  </div>
                </>
              )}
            </span>
          )}
          <button className={`btn ${help ? "on" : ""}`} aria-pressed={help} aria-label={t("map.help")} title={t("map.help")}
            onClick={() => setHelp(!help)}>?</button>
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={styles.big}>
          <canvas ref={mc.canvas} style={{ cursor }} {...mc.handlers} />
          {chosen && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.zone.title")}>
              <span>{t("map.zone.hint")}</span>
              <button className="btn" aria-pressed={chosen.after_hours}
                onClick={() => ms.updateZone({ ...chosen, after_hours: !chosen.after_hours })}>
                {t(chosen.after_hours ? "map.zone.afterHoursOn" : "map.zone.afterHoursOff")}
              </button>
              <button className="btn danger" onClick={remove}>{t("map.zone.delete")}</button>
              <button className="btn" onClick={() => setSelected(null)}>{t("map.zone.done")}</button>
            </div>
          )}
          {recordSel && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.kind.record")}>
              <span>{t("map.record.hint")}</span>
              <button className="btn danger" onClick={removeRecord}>{t("map.zone.delete")}</button>
              <button className="btn" onClick={() => setRecordSel(null)}>{t("map.zone.done")}</button>
            </div>
          )}
          {drawRange && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.kind.range")}>
              <span>{t("map.range.hint")}</span>
              {range.zones.length > 0 && <button className="btn danger" onClick={removeRange}>{t("map.range.delete")}</button>}
              <button className="btn" onClick={() => setDrawRange(false)}>{t("map.zone.done")}</button>
            </div>
          )}
          {prioArea && (
            <div className={styles.zoneBar} role="toolbar" aria-label={t("map.kind.priority")}>
              <input className="field" style={{ width: 120 }} maxLength={40} placeholder={t("map.priority.name")}
                aria-label={t("map.priority.name")} value={prioEdit.name}
                onChange={(e) => setPrioEdit({ ...prioEdit, name: e.target.value })} />
              <span>{t("map.priority.every")}</span>
              <input className="field" type="number" style={{ width: 64 }} min={2} max={240} step={1}
                aria-label={t("map.priority.hint")} value={prioEdit.every}
                onChange={(e) => setPrioEdit({ ...prioEdit, every: Number(e.target.value) })} />
              <span>{t("map.priority.minutes")}</span>
              <button className="btn danger" onClick={removePrio}>{t("map.zone.delete")}</button>
              <button className="btn primary" onClick={savePrio}>{t("map.zone.done")}</button>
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
        {(kind || help) && <p className={styles.tip}>{kind ? t("map.drawing") : t("map.tip")}</p>}
      </div>
    </div>
  );
}
