import { useEffect, useRef, useState } from "react";
import { api } from "../../api/rest";
import type {
  CaptureArea, CaptureClash, CaptureEstimate, CapturePlan, CaptureSettings, CaptureTurn, Vec2, Zone,
} from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { useCaps, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import type { MapView } from "../map/mapView";
import type { PaintLeg, PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import styles from "./patrol.module.css";

type Tool = "move" | "add" | "area";
const WAIT_MS = 400; // edits settle this long before the estimate is asked for
const GRAB_PX = 14; // a turn this close to the pointer is grabbed
const MIN_AREA_M = 0.5;
const DEG = 180 / Math.PI;
const r3 = (v: number) => Math.round(v * 1000) / 1000;
const gb = (bytes: number) => (bytes / 1e9).toFixed(bytes < 1e9 ? 2 : 1);
const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const DAYS = [0, 1, 2, 3, 4, 5, 6];

/** A new plan on the current map: nothing laid out yet, the page's capture settings, no start times. */
export function newPlan(mapId: string, name: string, settings: CaptureSettings): CapturePlan {
  return {
    id: `plan-${Date.now().toString(36)}`, name, map_id: mapId, version: 0, saved: 0,
    area: { x1: 0, y1: 0, x2: 0, y2: 0, dead_ends: false, two_lane_m: 1, lane_every_m: 1, single_every_m: 0.5 },
    path: [], turns: [], left_out: [], settings: { ...settings, route: "" },
    schedule: { enabled: false, once: [], times: [], days: [...DAYS], skip: [] },
  };
}

function newTurn(p: Vec2): CaptureTurn {
  return { x: r3(p[0]), y: r3(p[1]), sweep: null, speed: null, rounds: 1, photograph: true, auto: false, heading: 0, fits: "full" };
}

const NUMBERS = {
  two_lane_m: { min: 0.5, max: 5, step: 0.1 },
  lane_every_m: { min: 0.3, max: 5, step: 0.1 },
  single_every_m: { min: 0.2, max: 5, step: 0.1 },
  spin_speed: { min: 0.1, max: 0.8, step: 0.05 },
  frame_hz: { min: 0.5, max: 15, step: 0.5 },
} as const;
const clamp = (k: keyof typeof NUMBERS, v: number) =>
  Math.min(NUMBERS[k].max, Math.max(NUMBERS[k].min, Number.isFinite(v) ? v : NUMBERS[k].min));

interface Props {
  initial: CapturePlan;
  /** Places to turn added to it as it opens (a run's re-shoot points), not saved yet. */
  extraTurns?: Vec2[];
  onSaved: (p: CapturePlan) => void;
  onDeleted: (id: string) => void;
  /** A copy, not saved yet, with its start times switched off. */
  onCopy: (p: CapturePlan) => void;
}

/** A capture plan on the map (docs/capture-plans.md): draw its area, look at the tour laid out over it, move, add
 * and change its turns, set what it records and when it starts, save it as a new version and start it. */
export function PlanEditor({ initial, extraTurns, onSaved, onDeleted, onCopy }: Props) {
  const { t, note } = useI18n();
  const toast = useToast();
  const link = useLink();
  const { state } = useRobot();
  const caps = useCaps();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const [draft, setDraft] = useState<CapturePlan>(initial);
  const [savedJson, setSavedJson] = useState(initial.version ? JSON.stringify(initial) : "");
  const [tool, setTool] = useState<Tool>(initial.path.length ? "move" : "area");
  const [sel, setSel] = useState<number | null>(null);
  const [areaDraft, setAreaDraft] = useState<Omit<Zone, "id"> | null>(null);
  const [est, setEst] = useState<CaptureEstimate | null>(null);
  const [clashes, setClashes] = useState<CaptureClash[]>([]);
  const [lanes, setLanes] = useState<[number, number] | null>(null);
  const [busy, setBusy] = useState(false);
  const [once, setOnce] = useState("");
  const [time, setTime] = useState("22:00");
  const [skip, setSkip] = useState("");
  const drag = useRef<{ kind: "area"; from: Vec2 } | { kind: "turn"; i: number } | null>(null);
  const asked = useRef(0); // the newest prepare asked for: an older answer is dropped
  const live = state?.capture ?? null;
  const dirty = JSON.stringify(draft) !== savedJson;
  const sch = draft.schedule;

  // what it comes to, and start times that would run into a patrol, once edits settle
  const settle = JSON.stringify([draft.path, draft.turns, draft.settings, draft.schedule]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (draft.turns.length) void api.captureEstimatePlan(draft).then(setEst);
      else setEst(null);
      if (draft.schedule.enabled && draft.turns.length) void api.captureClashes(draft).then((c) => setClashes(c ?? []));
      else setClashes([]);
    }, WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [settle]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The plan as edited, its turns put in tour order and checked for room by the server; `keep` stays selected. */
  const prepare = (next: CapturePlan, keep?: Vec2) => {
    setDraft(next);
    const n = ++asked.current;
    void api.capturePrepare(next).then((p) => {
      if (!p || n !== asked.current) return;
      setDraft((d) => ({ ...d, turns: p.turns }));
      if (keep) {
        const i = p.turns.findIndex((tu) => Math.abs(tu.x - keep[0]) < 1e-6 && Math.abs(tu.y - keep[1]) < 1e-6);
        setSel(i >= 0 ? i : null);
      }
    });
  };

  useEffect(() => {
    if (extraTurns?.length) prepare({ ...initial, turns: [...initial.turns, ...extraTurns.map(newTurn)] });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const layOut = (area: CaptureArea) => {
    setBusy(true);
    const n = ++asked.current; // a check of the turns still on its way is for turns about to go
    void api.captureLayout(area).then((l) => {
      setBusy(false);
      if (n !== asked.current) return;
      if (!l || !l.turns.length) {
        toast(t("cplan.layoutFailed"), true);
        return;
      }
      setDraft((d) => ({ ...d, area, path: l.path, turns: l.turns, left_out: l.left_out }));
      setLanes([l.two_lane_m, l.one_lane_m]);
      setSel(null);
      setTool("move");
    });
  };

  const hit = (view: MapView, px: Vec2): number | null => {
    let best: number | null = null, near = GRAB_PX * (devicePixelRatio || 1);
    draft.turns.forEach((tu, i) => {
      const [x, y] = view.toCanvas(tu.x, tu.y);
      const d = Math.hypot(x - px[0], y - px[1]);
      if (d < near) { near = d; best = i; }
    });
    return best;
  };

  const stops: PaintStop[] = draft.turns.map((tu, i) => ({
    x: tu.x, y: tu.y, selected: i === sel,
    text: tu.fits === "none" ? "✕" : "↻",
    color: tu.fits === "none" ? "#8e8e93" : !tu.photograph ? "#64d2ff" : tu.fits === "sector" ? "#ff9f0a" : "#0a84ff",
    sweep: tu.fits === "sector" && tu.sweep ? tu.sweep : null,
  }));
  const legs: PaintLeg[] = [
    ...draft.path.map((points) => ({ points, kind: "route" as const })),
    ...draft.left_out.map((points) => ({ points, kind: "home" as const })),
  ];
  const area = areaDraft ?? (draft.area.x1 !== draft.area.x2 ? draft.area : null);
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops, legs, area, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), cover: null, looks: [], pose: state?.pose ?? null,
      labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
    onGrab: (p, view, px) => {
      if (tool === "area") {
        drag.current = { kind: "area", from: p };
        setAreaDraft({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
        return true;
      }
      if (tool === "move") {
        const i = hit(view, px);
        if (i != null) {
          setSel(i);
          drag.current = { kind: "turn", i };
          return true;
        }
      }
      return false;
    },
    onGrabMove: (p) => {
      const d = drag.current;
      if (!d) return;
      if (d.kind === "area") setAreaDraft({ x1: d.from[0], y1: d.from[1], x2: p[0], y2: p[1] });
      else setDraft((pl) => ({
        ...pl, turns: pl.turns.map((tu, i) => (i === d.i ? { ...tu, x: r3(p[0]), y: r3(p[1]), auto: false } : tu)),
      }));
    },
    onGrabEnd: (p) => {
      const d = drag.current;
      drag.current = null;
      if (!d) return;
      if (d.kind === "area") {
        setAreaDraft(null);
        const [x1, x2] = [Math.min(d.from[0], p[0]), Math.max(d.from[0], p[0])];
        const [y1, y2] = [Math.min(d.from[1], p[1]), Math.max(d.from[1], p[1])];
        if (x2 - x1 < MIN_AREA_M || y2 - y1 < MIN_AREA_M) return;
        layOut({ ...draft.area, x1: r3(x1), y1: r3(y1), x2: r3(x2), y2: r3(y2) });
        return;
      }
      const moved = draft.turns.map((tu, i) => (i === d.i ? { ...tu, x: r3(p[0]), y: r3(p[1]), auto: false } : tu));
      prepare({ ...draft, turns: moved }, [r3(p[0]), r3(p[1])]);
    },
    onClick: (p) => {
      if (tool === "add") {
        const tu = newTurn(p);
        prepare({ ...draft, turns: [...draft.turns, tu] }, [tu.x, tu.y]);
      } else if (tool === "move") setSel(null);
    },
  });

  const cur = sel != null ? draft.turns[sel] ?? null : null;
  const setTurn = (patch: Partial<CaptureTurn>) => {
    if (sel == null || !cur) return;
    prepare({ ...draft, turns: draft.turns.map((x, i) => (i === sel ? { ...x, ...patch, auto: false } : x)) }, [cur.x, cur.y]);
  };
  const setArea = <K extends keyof CaptureArea>(k: K, v: CaptureArea[K]) => setDraft((d) => ({ ...d, area: { ...d.area, [k]: v } }));
  const setSetting = <K extends keyof CaptureSettings>(k: K, v: CaptureSettings[K]) =>
    setDraft((d) => ({ ...d, settings: { ...d.settings, [k]: v } }));
  const setSchedule = (patch: Partial<CapturePlan["schedule"]>) => setDraft((d) => ({ ...d, schedule: { ...d.schedule, ...patch } }));

  const save = () => {
    setBusy(true);
    void api.saveCapturePlan(draft).then((p) => {
      setBusy(false);
      if (!p) {
        toast(t("cplan.saveFailed"), true);
        return;
      }
      setDraft(p);
      setSavedJson(JSON.stringify(p));
      toast(t("cplan.saved", { v: p.version }));
      onSaved(p);
    });
  };
  const remove = () => {
    if (!confirm(t("cplan.deleteConfirm", { name: draft.name }))) return;
    if (!draft.version) {
      onDeleted(draft.id);
      return;
    }
    void api.deleteCapturePlan(draft.id).then((r) => (r ? onDeleted(draft.id) : toast(t("cplan.saveFailed"), true)));
  };
  const start = () => {
    if (!link.act({ t: "capture_start", plan: draft.id, settings: null, points: [], parent: null })) {
      toast(t("toast.someoneElse"), true);
    }
  };

  const num = (value: number, k: keyof typeof NUMBERS, label: UiKey, onChange: (v: number) => void, sub?: string) => (
    <div className={styles.row}>
      <div className={styles.main}>
        <div className={styles.name}>{t(label)}</div>
        {sub && <div className={styles.sub}>{sub}</div>}
      </div>
      <input className="field" type="number" style={{ width: 84 }} aria-label={t(label)} min={NUMBERS[k].min}
        max={NUMBERS[k].max} step={NUMBERS[k].step} value={value} onChange={(e) => onChange(clamp(k, Number(e.target.value)))} />
    </div>
  );
  const sw = (on: boolean, label: UiKey, onChange: (v: boolean) => void) => (
    <div className={styles.row}>
      <div className={styles.main}><div className={styles.name}>{t(label)}</div></div>
      <button className={`${styles.switch} ${on ? styles.on : ""}`} role="switch" aria-checked={on} aria-label={t(label)}
        onClick={() => onChange(!on)} />
    </div>
  );
  const counts = { full: 0, sector: 0, none: 0 };
  for (const tu of draft.turns) counts[tu.fits] += 1;
  const sweepDeg = (s: [number, number]) => Math.round((((s[1] - s[0]) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI) * DEG);

  return (
    <>
      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} style={{ cursor: tool === "move" ? "default" : "crosshair" }} />
          <div className={`${styles.float} ${styles.legend}`} style={{ left: 10, bottom: 10 }}>
            <span>{t(tool === "area" ? "cplan.drawArea" : tool === "add" ? "cplan.addHint" : "cplan.legend")}</span>
          </div>
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        <div className={styles.toggles}>
          <h4>{t("cplan.sec.turns")}</h4>
          <div className={styles.row} style={{ gridColumn: "1 / -1" }}>
            <div className={styles.seg}>
              {(["move", "add", "area"] as const).map((k) => (
                <button key={k} className={tool === k ? styles.on : ""} onClick={() => setTool(k)}>{t(`cplan.tool.${k}`)}</button>
              ))}
            </div>
            <div className={styles.main}>
              <div className={styles.sub}>{t("cplan.turnsSummary", { a: counts.full, b: counts.sector, c: counts.none })}</div>
              {lanes && <div className={styles.sub}>{t("cplan.lanes", { a: Math.round(lanes[0]), b: Math.round(lanes[1]) })}</div>}
            </div>
          </div>
          <div className={styles.row} style={{ gridColumn: "1 / -1", height: 92, flexDirection: "column", alignItems: "stretch", justifyContent: "center", gap: 8 }}>
            {!cur ? (
              <div className={styles.sub}>{t(draft.turns.length ? "cplan.pickTurn" : "cplan.drawFirst")}</div>
            ) : (<>
              <div className="row" style={{ gap: 8 }}>
                <div className={styles.main}>
                  <div className={styles.name}>
                    {t("cplan.turn.title", { n: (sel ?? 0) + 1 })}
                    <span className={`${styles.sub} ${cur.fits === "none" ? styles.bad : ""}`} style={{ marginLeft: 8 }}>
                      {cur.fits === "full" ? t("cplan.fits.full")
                        : cur.fits === "sector" && cur.sweep ? t("cplan.fits.sector", { deg: sweepDeg(cur.sweep) }) : t("cplan.fits.none")}
                    </span>
                  </div>
                </div>
                <button className={`${styles.mini} ${cur.photograph ? styles.on : ""}`} aria-pressed={cur.photograph}
                  onClick={() => setTurn({ photograph: !cur.photograph })}>{t("cplan.turn.photograph")}</button>
                <button className={styles.mini} onClick={() => {
                  setSel(null);
                  prepare({ ...draft, turns: draft.turns.filter((_, i) => i !== sel) });
                }}>{t("cplan.turn.delete")}</button>
              </div>
              <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
                <div className={styles.seg}>
                  <button className={cur.sweep == null ? styles.on : ""} onClick={() => setTurn({ sweep: null })}>{t("cplan.turn.full")}</button>
                  <button className={cur.sweep != null ? styles.on : ""}
                    onClick={() => setTurn({ sweep: cur.sweep ?? [r3(cur.heading - Math.PI / 2), r3(cur.heading + Math.PI / 2)] })}>
                    {t("cplan.turn.sector")}
                  </button>
                </div>
                {cur.sweep && (["0", "1"] as const).map((k) => (
                  <label key={k} className={styles.sub} style={{ display: "flex", alignItems: "center", gap: 4 }}>
                    {t(k === "0" ? "cplan.turn.from" : "cplan.turn.to")}
                    <input className="field" type="number" style={{ width: 64 }} step={5}
                      value={Math.round(cur.sweep![Number(k)]! * DEG)}
                      onChange={(e) => {
                        const s = [...cur.sweep!] as [number, number];
                        s[Number(k)] = r3(Number(e.target.value) / DEG);
                        setTurn({ sweep: s });
                      }} />
                  </label>
                ))}
                <label className={styles.sub} style={{ display: "flex", alignItems: "center", gap: 4 }} title={t("cplan.turn.speed")}>
                  {t("cplan.turn.speedShort")}
                  <input className="field" type="number" style={{ width: 64 }} min={0.1} max={0.8} step={0.05}
                    placeholder={String(draft.settings.spin_speed)} aria-label={t("cplan.turn.speed")}
                    value={cur.speed ?? ""} onChange={(e) => setTurn({ speed: e.target.value ? Math.min(0.8, Math.max(0.1, Number(e.target.value))) : null })} />
                </label>
                <label className={styles.sub} style={{ display: "flex", alignItems: "center", gap: 4 }}>
                  {t("cplan.turn.rounds")}
                  <input className="field" type="number" style={{ width: 52 }} min={1} max={5} step={1} value={cur.rounds}
                    onChange={(e) => setTurn({ rounds: Math.min(5, Math.max(1, Math.round(Number(e.target.value)) || 1)) })} />
                </label>
              </div>
            </>)}
          </div>
        </div>
      </div>

      <div className={styles.right}>
        <div className={styles.secHead}>
          <span>{t("cplan.name")}</span>
          <span>{draft.version ? t("cplan.version", { v: draft.version, at: hhmm(draft.saved) }) : t("cplan.notSaved")}
            {dirty && draft.version ? ` · ${t("cplan.unsaved")}` : ""}</span>
        </div>
        <div className={styles.card}>
          <div className={styles.row}>
            <input className="field" style={{ flex: 1 }} aria-label={t("cplan.name")} maxLength={100} value={draft.name}
              onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} />
          </div>
        </div>

        <div className={styles.secHead}><span>{t("cplan.sec.area")}</span></div>
        <div className={styles.card}>
          {sw(draft.area.dead_ends, "cplan.deadEnds", (v) => setArea("dead_ends", v))}
          {num(draft.area.two_lane_m, "two_lane_m", "cplan.twoLane", (v) => setArea("two_lane_m", v))}
          {num(draft.area.lane_every_m, "lane_every_m", "cplan.laneEvery", (v) => setArea("lane_every_m", v))}
          {num(draft.area.single_every_m, "single_every_m", "cplan.singleEvery", (v) => setArea("single_every_m", v))}
          <div className={styles.row}>
            <button className={styles.mini} disabled={busy || draft.area.x1 === draft.area.x2} onClick={() => {
              if (draft.turns.some((tu) => !tu.auto) && !confirm(t("cplan.relayoutLoses"))) return;
              layOut(draft.area);
            }}>{busy ? "…" : t("cplan.relayout")}</button>
          </div>
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.keep")}</span></div>
        <div className={styles.card}>
          {num(draft.settings.spin_speed, "spin_speed", "capture.spinSpeed", (v) => setSetting("spin_speed", v),
            t("capture.perTurn", { s: Math.round((2 * Math.PI) / draft.settings.spin_speed) }))}
          {num(draft.settings.frame_hz, "frame_hz", "capture.frameHz", (v) => setSetting("frame_hz", v))}
          <div className={styles.row}>
            <div className={styles.main}><div className={styles.name}>{t("capture.cameras")}</div></div>
            {(caps?.cameras ?? []).map((c) => {
              const on = draft.settings.cameras.includes(c.id);
              return (
                <button key={c.id} className={`${styles.mini} ${on ? styles.on : ""}`} aria-pressed={on} onClick={() => {
                  const next = on ? draft.settings.cameras.filter((x) => x !== c.id) : [...draft.settings.cameras, c.id];
                  if (next.length) setSetting("cameras", next);
                }}>{t(c.role === "back" ? "capture.cam.back" : "capture.cam.front")}</button>
              );
            })}
          </div>
          {sw(draft.settings.people_tiles, "cplan.peopleTiles", (v) => setSetting("people_tiles", v))}
          {sw(draft.settings.skip_still, "capture.skipStill", (v) => setSetting("skip_still", v))}
          {sw(draft.settings.lights_off, "capture.lightsOff", (v) => setSetting("lights_off", v))}
        </div>

        <div className={styles.secHead}><span>{t("cplan.sec.when")}</span></div>
        <div className={styles.card}>
          {sw(draft.schedule.enabled, "cplan.scheduleOn", (v) => setSchedule({ enabled: v }))}
          <div className={`${styles.row} ${styles.wrap}`}>
            <span className={styles.sub}>{t("cplan.once")}</span>
            {sch.once.map((o) => (
              <span key={o} className={styles.tag}>{o.slice(5).replace("-", "/").replace("T", " ")}
                <button aria-label="✕" onClick={() => setSchedule({ once: sch.once.filter((x) => x !== o) })}>✕</button>
              </span>
            ))}
            <input type="datetime-local" className={styles.picker} value={once} aria-label={t("cplan.once")}
              onChange={(e) => setOnce(e.target.value)} />
            <button className={styles.mini} onClick={() => {
              const at = once.slice(0, 16);
              if (/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(at) && !sch.once.includes(at)) setSchedule({ once: [...sch.once, at].sort() });
              setOnce("");
            }}>{t("cplan.add")}</button>
          </div>
          <div className={`${styles.row} ${styles.wrap}`}>
            <span className={styles.sub}>{t("cplan.weekly")}</span>
            {sch.times.map((hm) => (
              <span key={hm} className={styles.tag}>{hm}
                <button aria-label="✕" onClick={() => setSchedule({ times: sch.times.filter((x) => x !== hm) })}>✕</button>
              </span>
            ))}
            <input type="time" className={styles.picker} value={time} aria-label={t("cplan.weekly")} onChange={(e) => setTime(e.target.value)} />
            <button className={styles.mini} onClick={() => {
              if (/^\d\d:\d\d$/.test(time) && !sch.times.includes(time)) setSchedule({ times: [...sch.times, time].sort() });
            }}>{t("cplan.add")}</button>
          </div>
          <div className={styles.row}>
            <div className={styles.days}>
              {DAYS.map((d) => {
                const on = sch.days.includes(d);
                return (
                  <button key={d} className={`${styles.day} ${on ? styles.on : ""}`} aria-pressed={on}
                    onClick={() => setSchedule({ days: on ? sch.days.filter((x) => x !== d) : [...sch.days, d].sort() })}>
                    {t(`day.${d}` as UiKey)}
                  </button>
                );
              })}
            </div>
          </div>
          <div className={`${styles.row} ${styles.wrap}`}>
            <span className={styles.sub}>{t("patrol.schedule.skip")}</span>
            {sch.skip.map((d) => (
              <span key={d} className={styles.tag}>{d.slice(5).replace("-", "/")}
                <button aria-label="✕" onClick={() => setSchedule({ skip: sch.skip.filter((x) => x !== d) })}>✕</button>
              </span>
            ))}
            <input type="date" className={styles.picker} value={skip} onChange={(e) => setSkip(e.target.value)} />
            <button className={styles.mini} onClick={() => {
              if (/^\d{4}-\d\d-\d\d$/.test(skip) && !sch.skip.includes(skip)) setSchedule({ skip: [...sch.skip, skip].sort() });
            }}>＋</button>
          </div>
          <div className={styles.row}><p className={styles.hint}>{t("cplan.scheduleRules")}</p></div>
          {clashes.slice(0, 4).map((c) => (
            <div key={`${c.at}${c.patrol_at}${c.route}`} className={styles.row}>
              <div className={`${styles.sub} ${styles.bad}`}>
                {t("cplan.clash", { at: c.at.replace("T", " "), route: c.route, patrol: c.patrol_at.slice(11) })}
              </div>
            </div>
          ))}
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.estimate")}</span></div>
        <div className={styles.card}>
          <div className={styles.row}>
            <div className={styles.main}>
              {est ? (
                <>
                  <div className={styles.name}>{t("capture.est.photos", { n: est.photos.toLocaleString() })}</div>
                  <div className={styles.sub}>
                    {t("capture.est.size", { gb: gb(est.bytes) })} · {t("capture.est.time", { m: Math.round(est.seconds / 60) })}
                    {" · "}{t("capture.est.spins", { n: est.spins })} · {t("capture.est.path", { m: est.path_m })}
                  </div>
                  {est.mask_load != null && (
                    <div className={`${styles.sub} ${est.dropped_share ? styles.bad : ""}`}>
                      {t("cplan.est.mask", { pct: Math.round(est.mask_load * 100) })}
                      {est.dropped_share ? ` · ${t("cplan.est.dropped", { pct: Math.round(est.dropped_share * 100) })}` : ""}
                    </div>
                  )}
                </>
              ) : <div className={styles.sub}>{draft.turns.length ? "…" : t("cplan.drawFirst")}</div>}
            </div>
          </div>
        </div>

        {live ? (
          <div className={styles.card} style={{ marginTop: 12 }}>
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{t(`capture.phase.${live.phase}`)}</div>
                <div className={styles.sub}>
                  {t("capture.banner.line", { n: live.photos, gb: gb(live.bytes), a: live.spins_done, b: live.spins_planned })}
                </div>
              </div>
              <button className={`btn ${styles.danger}`} onClick={() => { if (!link.act({ t: "capture_stop" })) toast(t("toast.someoneElse"), true); }}>
                {t("capture.stop")}
              </button>
            </div>
          </div>
        ) : (
          <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: "wrap" }}>
            <button className="btn" onClick={remove}>{t("cplan.delete")}</button>
            <button className="btn" disabled={!draft.turns.length} onClick={() => onCopy({
              ...draft, id: `plan-${Date.now().toString(36)}`, version: 0, saved: 0,
              name: t("cplan.copyName", { name: draft.name }), schedule: { ...draft.schedule, enabled: false },
            })}>{t("cplan.copy")}</button>
            <span style={{ flex: 1 }} />
            <button className="btn" disabled={busy || !dirty || !draft.turns.length || !draft.name.trim()} onClick={save}>
              {t("cplan.save")}
            </button>
            <button className="btn primary" disabled={dirty || !draft.version || !!state?.patrol} title={dirty ? t("cplan.startNeedsSave") : ""}
              onClick={start}>{t("cplan.start")}</button>
          </div>
        )}
        {state?.patrol && <p className={styles.hint} style={{ margin: "8px 4px" }}>{note({ code: "patrol_running", params: {} })}</p>}
      </div>
    </>
  );
}
