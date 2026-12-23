import { useEffect, useRef, useState } from "react";
import { api } from "../../api/rest";
import type {
  CaptureArea, CaptureAuto, CaptureClash, CaptureEstimate, CaptureForecast, CaptureLeg, CapturePlan, CaptureSettings,
  CaptureTurn, Vec2, Rect,
} from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { useCaps, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import type { MapView } from "../map/mapView";
import type { PaintCover, PaintLeg, PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import {
  insertPoint, jumps, lengthOf, movePoint, nearest, newLeg, removePoint, reverse, shift, splitAt,
} from "./planPath";
import { useSeriesLine } from "./CaptureBanner";
import styles from "./patrol.module.css";
import { Hint } from "../../ui/Hint";

type Tool = "move" | "add" | "area" | "line" | "zigzag";
const TOOLS: Tool[] = ["move", "add", "line", "zigzag", "area"];
const WAIT_MS = 400; // edits settle this long before the estimate is asked for
const GRAB_PX = 14; // a turn this close to the pointer is grabbed
const POINT_PX = 10; // a leg's point this close
const LINE_PX = 8; // a leg this close
const MIN_AREA_M = 0.5;
const DEG = 180 / Math.PI;
const r3 = (v: number) => Math.round(v * 1000) / 1000;
const r3p = (p: Vec2): Vec2 => [r3(p[0]), r3(p[1])];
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
  drive_speed: { min: 0.05, max: 1, step: 0.05 },
  spacing: { min: 0.3, max: 5, step: 0.1 },
  tof_hz: { min: 1, max: 10, step: 1 },
} as const;
const clamp = (k: keyof typeof NUMBERS, v: number) =>
  Math.min(NUMBERS[k].max, Math.max(NUMBERS[k].min, Number.isFinite(v) ? v : NUMBERS[k].min));
const samePoints = (a: Vec2[], b: Vec2[]) => a.length === b.length && a.every((p, i) => p[0] === b[i]![0] && p[1] === b[i]![1]);

const AUTO_KEY = "cockpit.captureAuto"; // how this viewer last set an auto re-shoot
const AUTO: CaptureAuto = { target: 0.8, rounds: 3, charge_below: 40, charge_to: 80 };

function loadAuto(): CaptureAuto {
  try {
    const v = JSON.parse(localStorage.getItem(AUTO_KEY) ?? "null") as Partial<CaptureAuto> | null;
    return v ? { ...AUTO, ...v } : AUTO;
  } catch {
    return AUTO;
  }
}

function saveAuto(a: CaptureAuto): void {
  try {
    localStorage.setItem(AUTO_KEY, JSON.stringify(a));
  } catch {
    // a convenience only
  }
}

interface Props {
  initial: CapturePlan;
  /** Places to turn added to it as it opens (a run's re-shoot points), not saved yet. */
  extraTurns?: Vec2[];
  onSaved: (p: CapturePlan) => void;
  onDeleted: (id: string) => void;
  /** A copy, not saved yet, with its start times switched off. */
  onCopy: (p: CapturePlan) => void;
}

type Drag =
  | { kind: "area"; from: Vec2 }
  | { kind: "box"; from: Vec2 }
  | { kind: "turn"; i: number }
  | { kind: "point"; leg: number; k: number }
  | { kind: "insert"; leg: number; seg: number; at: Vec2 }; // on a selected leg's line: a point goes in once it moves

/** A capture plan on the map (docs/capture-plans.md): draw its area and look at the tour laid out over it; draw,
 * sweep, move, cut and change its legs and its turns; set what it records and when it starts; save it as a new
 * version and start it. */
export function PlanEditor({ initial, extraTurns, onSaved, onDeleted, onCopy }: Props) {
  const { t, note } = useI18n();
  const hasDepth = useFeature("depth_camera");
  const toast = useToast();
  const link = useLink();
  const { state } = useRobot();
  const caps = useCaps();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const [draft, setDraft] = useState<CapturePlan>(initial);
  const [savedJson, setSavedJson] = useState(initial.version ? JSON.stringify(initial) : "");
  const [tool, setTool] = useState<Tool>(initial.path.length || initial.turns.length ? "move" : "area");
  const [sel, setSel] = useState<number | null>(null); // a turn...
  const [selLeg, setSelLeg] = useState<number | null>(null); // ...or a leg, and maybe one of its points
  const [selPt, setSelPt] = useState<number | null>(null);
  const [areaDraft, setAreaDraft] = useState<Rect | null>(null);
  const [boxDraft, setBoxDraft] = useState<Rect | null>(null);
  const [lineDraft, setLineDraft] = useState<Vec2[]>([]);
  const [spacing, setSpacing] = useState(1.0);
  const [est, setEst] = useState<CaptureEstimate | null>(null);
  const [fc, setFc] = useState<{ f: CaptureForecast; of: string } | null>(null); // the forecast, and the plan it was for
  const [fcBusy, setFcBusy] = useState(false);
  const [fcShow, setFcShow] = useState(true);
  const [clashes, setClashes] = useState<CaptureClash[]>([]);
  const [lanes, setLanes] = useState<[number, number] | null>(null);
  const [busy, setBusy] = useState(false);
  const [once, setOnce] = useState("");
  const [time, setTime] = useState("22:00");
  const [skip, setSkip] = useState("");
  const drag = useRef<Drag | null>(null);
  const asked = useRef(0); // the newest prepare asked for: an older answer is dropped
  const live = state?.capture ?? null;
  const series = state?.capture_series ?? null;
  const [auto, setAuto] = useState<CaptureAuto>(() => loadAuto());
  const seriesLine = useSeriesLine();
  const dirty = JSON.stringify(draft) !== savedJson;
  const sch = draft.schedule;
  const anything = draft.turns.length > 0 || draft.path.length > 0;

  // what it comes to, and start times that would run into a patrol, once edits settle
  const settle = JSON.stringify([draft.path, draft.turns, draft.settings, draft.schedule]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (anything) void api.captureEstimatePlan(draft).then(setEst);
      else setEst(null);
      if (draft.schedule.enabled && anything) void api.captureClashes(draft).then((c) => setClashes(c ?? []));
      else setClashes([]);
    }, WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [settle]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The plan as edited, its turns put in tour order and checked for room and its legs checked against zones and
   * walls by the server; `keep` stays selected. A leg changed since keeps its own (unchecked) state. */
  const prepare = (next: CapturePlan, keep?: Vec2) => {
    setDraft(next);
    const n = ++asked.current;
    void api.capturePrepare(next).then((p) => {
      if (!p || n !== asked.current) return;
      setDraft((d) => ({
        ...d, turns: p.turns,
        path: d.path.map((leg, i) => (p.path[i] && samePoints(p.path[i]!.points, leg.points) ? { ...leg, issue: p.path[i]!.issue } : leg)),
      }));
      if (keep) {
        const i = p.turns.findIndex((tu) => Math.abs(tu.x - keep[0]) < 1e-6 && Math.abs(tu.y - keep[1]) < 1e-6);
        setSel(i >= 0 ? i : null);
      }
    });
  };

  useEffect(() => {
    if (extraTurns?.length) prepare({ ...initial, turns: [...initial.turns, ...extraTurns.map(newTurn)] });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const select = (what: { turn?: number; leg?: number; pt?: number } = {}) => {
    setSel(what.turn ?? null);
    setSelLeg(what.leg ?? null);
    setSelPt(what.pt ?? null);
  };

  /** Hand edits (legs drawn or changed, turns moved or added) a new layout would replace: ask first. */
  const handEdited = draft.turns.some((tu) => !tu.auto) || draft.path.length > 0;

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
      select();
      setTool("move");
    });
  };

  const setLegs = (path: CaptureLeg[], keepSel?: { leg: number; pt?: number }) => {
    prepare({ ...draft, path });
    if (keepSel) select(keepSel);
  };

  const finishLine = () => {
    if (lineDraft.length >= 2) {
      setLegs([...draft.path, newLeg(lineDraft.map(r3p))], { leg: draft.path.length });
      setTool("move");
    }
    setLineDraft([]);
  };

  const hitTurn = (view: MapView, px: Vec2): number | null => {
    let best: number | null = null, near = GRAB_PX * (devicePixelRatio || 1);
    draft.turns.forEach((tu, i) => {
      const [x, y] = view.toCanvas(tu.x, tu.y);
      const d = Math.hypot(x - px[0], y - px[1]);
      if (d < near) { near = d; best = i; }
    });
    return best;
  };
  /** A leg's point under the pointer: of leg `only`, or of any. */
  const hitPoint = (view: MapView, px: Vec2, only?: number): { leg: number; k: number } | null => {
    for (const li of only != null ? [only] : [...draft.path.keys()]) {
      const k = draft.path[li]?.points.findIndex(([x, y]) => {
        const [a, b] = view.toCanvas(x, y);
        return Math.hypot(a - px[0], b - px[1]) < POINT_PX * (devicePixelRatio || 1);
      }) ?? -1;
      if (k >= 0) return { leg: li, k };
    }
    return null;
  };
  /** A leg under the pointer (leg `only`, or any), and where on it. */
  const hitLeg = (view: MapView, p: Vec2, only?: number): { leg: number; seg: number; at: Vec2 } | null => {
    for (const li of only != null ? [only] : [...draft.path.keys()]) {
      const n = nearest(draft.path[li]!.points, p);
      if (n.d * view.ppm < LINE_PX * (devicePixelRatio || 1)) return { leg: li, seg: n.seg, at: r3p(n.at) };
    }
    return null;
  };

  const planKey = JSON.stringify({ p: draft.path, t: draft.turns, s: draft.settings, a: draft.area });
  const fcFresh = !!fc && fc.of === planKey;
  const cover: PaintCover | null = fc && fcShow ? {
    cell: fc.f.cell, target: [...fc.f.good, ...fc.f.weak, ...fc.f.missed],
    covered: new Set(fc.f.good.map(([i, j]) => `${i},${j}`)), weak: new Set(fc.f.weak.map(([i, j]) => `${i},${j}`)),
  } : null;
  const lonely: PaintStop[] = fc && fcShow ? fc.f.lonely.map(([x, y]) => ({ x, y, text: "!", color: "#ffd60a" })) : [];
  const runForecast = async () => {
    setFcBusy(true);
    const key = planKey;
    const f = await api.captureForecast(draft);
    setFcBusy(false);
    if (f) { setFc({ f, of: key }); setFcShow(true); } else toast(t("cplan.fc.failed"), true);
  };
  const stops: PaintStop[] = draft.turns.map((tu, i) => ({
    x: tu.x, y: tu.y, selected: i === sel,
    text: tu.fits === "none" || tu.fits === "cut_off" ? "✕" : "↻",
    color: tu.fits === "cut_off" ? "#ff453a" : tu.fits === "none" ? "#8e8e93" : !tu.photograph ? "#64d2ff"
      : tu.fits === "sector" ? "#ff9f0a" : "#3aa0d8",
    sweep: tu.fits === "sector" && tu.sweep ? tu.sweep : null,
  }));
  const legs: PaintLeg[] = [
    ...draft.left_out.map((points) => ({ points, kind: "home" as const })),
    ...jumps(draft.path).map((points) => ({ points, kind: "jump" as const })),
    ...draft.path.map((leg, i) => ({
      points: leg.points, selected: i === selLeg,
      kind: leg.issue ? "legBad" as const : leg.photograph ? "leg" as const : "legOff" as const,
    })),
    ...(lineDraft.length > 1 ? [{ points: lineDraft, kind: "draft" as const }] : []),
  ];
  const area = areaDraft ?? (draft.area.x1 !== draft.area.x2 ? draft.area : null);
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops: [...stops, ...lonely], legs, area, box: boxDraft, shelves: [], pin: null,
      vertices: selLeg != null ? draft.path[selLeg]?.points ?? [] : lineDraft, vertex: selPt,
      locations: locations.filter((l) => l.id === "home"), cover, quietZones: !!cover, looks: [], pose: state?.pose ?? null,
      labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
    onGrab: (p, view, px) => {
      if (tool === "area" || tool === "zigzag") {
        drag.current = tool === "area" ? { kind: "area", from: p } : { kind: "box", from: p };
        (tool === "area" ? setAreaDraft : setBoxDraft)({ x1: p[0], y1: p[1], x2: p[0], y2: p[1] });
        return true;
      }
      if (tool !== "move") return false;
      // a selected leg is being shaped: its points and its line come before the turns on it
      const grabPoint = (pt: { leg: number; k: number }) => {
        select({ leg: pt.leg, pt: pt.k });
        drag.current = { kind: "point", leg: pt.leg, k: pt.k };
        return true;
      };
      if (selLeg != null) {
        const pt = hitPoint(view, px, selLeg);
        if (pt) return grabPoint(pt);
        const on = hitLeg(view, p, selLeg);
        if (on) { // a new point there once it is dragged
          drag.current = { kind: "insert", leg: on.leg, seg: on.seg, at: on.at };
          return true;
        }
      }
      const ti = hitTurn(view, px);
      if (ti != null) {
        select({ turn: ti });
        drag.current = { kind: "turn", i: ti };
        return true;
      }
      const pt = hitPoint(view, px);
      if (pt) return grabPoint(pt);
      const on = hitLeg(view, p);
      if (on) {
        select({ leg: on.leg });
        return true;
      }
      return false;
    },
    onGrabMove: (p) => {
      let d = drag.current;
      if (!d) return;
      if (d.kind === "insert") { // the first move: the new point goes in, and is dragged from there
        const ins = d;
        setDraft((pl) => ({ ...pl, path: pl.path.map((leg, i) => (i === ins.leg ? insertPoint(leg, ins.seg, ins.at) : leg)) }));
        select({ leg: ins.leg, pt: ins.seg + 1 });
        d = drag.current = { kind: "point", leg: ins.leg, k: ins.seg + 1 };
      }
      if (d.kind === "area") setAreaDraft({ x1: d.from[0], y1: d.from[1], x2: p[0], y2: p[1] });
      else if (d.kind === "box") setBoxDraft({ x1: d.from[0], y1: d.from[1], x2: p[0], y2: p[1] });
      else if (d.kind === "turn") setDraft((pl) => ({
        ...pl, turns: pl.turns.map((tu, i) => (i === d.i ? { ...tu, x: r3(p[0]), y: r3(p[1]), auto: false } : tu)),
      }));
      else setDraft((pl) => ({ ...pl, path: pl.path.map((leg, i) => (i === d.leg ? movePoint(leg, d.k, r3p(p)) : leg)) }));
    },
    onGrabEnd: (p, moved) => {
      const d = drag.current;
      drag.current = null;
      if (!d || (!moved && d.kind !== "area" && d.kind !== "box")) return; // let go in place: only selected
      if (d.kind === "area" || d.kind === "box") {
        (d.kind === "area" ? setAreaDraft : setBoxDraft)(null);
        const [x1, x2] = [Math.min(d.from[0], p[0]), Math.max(d.from[0], p[0])];
        const [y1, y2] = [Math.min(d.from[1], p[1]), Math.max(d.from[1], p[1])];
        if (x2 - x1 < MIN_AREA_M || y2 - y1 < MIN_AREA_M) return;
        if (d.kind === "area") {
          if (handEdited && !confirm(t("cplan.relayoutLoses"))) return;
          layOut({ ...draft.area, x1: r3(x1), y1: r3(y1), x2: r3(x2), y2: r3(y2) });
          return;
        }
        setBusy(true);
        void api.captureZigzag({ x1: r3(x1), y1: r3(y1), x2: r3(x2), y2: r3(y2), spacing_m: spacing }).then((leg) => {
          setBusy(false);
          if (!leg) {
            toast(t("cplan.zigFailed"), true);
            return;
          }
          setLegs([...draft.path, leg], { leg: draft.path.length });
          setTool("move");
        });
        return;
      }
      if (d.kind === "turn") {
        const turns = draft.turns.map((tu, i) => (i === d.i ? { ...tu, x: r3(p[0]), y: r3(p[1]), auto: false } : tu));
        prepare({ ...draft, turns }, [r3(p[0]), r3(p[1])]);
        return;
      }
      if (d.kind === "insert") return; // turned into a point drag on its first move
      setLegs(draft.path.map((leg, i) => (i === d.leg ? movePoint(leg, d.k, r3p(p)) : leg)), { leg: d.leg, pt: d.k });
    },
    onClick: (p) => {
      if (tool === "add") {
        const tu = newTurn(p);
        prepare({ ...draft, turns: [...draft.turns, tu] }, [tu.x, tu.y]);
      } else if (tool === "line") setLineDraft((l) => [...l, r3p(p)]);
      else if (tool === "move") select();
    },
  });

  const cur = sel != null ? draft.turns[sel] ?? null : null;
  const leg = selLeg != null ? draft.path[selLeg] ?? null : null;
  const setTurn = (patch: Partial<CaptureTurn>) => {
    if (sel == null || !cur) return;
    prepare({ ...draft, turns: draft.turns.map((x, i) => (i === sel ? { ...x, ...patch, auto: false } : x)) }, [cur.x, cur.y]);
  };
  const setLeg = (patch: Partial<CaptureLeg>) => {
    if (selLeg == null) return;
    setDraft((d) => ({ ...d, path: d.path.map((l, i) => (i === selLeg ? { ...l, ...patch } : l)) }));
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
  const start = async (withAuto = false) => {
    const c = await api.captureChecks(draft); // warnings only: it sets off all the same if asked to
    const warn = [
      ...(c?.dark ? [t(c.lights ? "cplan.check.darkLit" : "cplan.check.dark", { v: Math.round(c.far ?? 0) })] : []),
      ...(c && c.blocked.length ? [t("cplan.check.blocked", { n: c.blocked.length })] : []),
    ];
    if (warn.length && !window.confirm(`${warn.join("\n\n")}\n\n${t("cplan.check.goAnyway")}`)) return;
    const sent = withAuto
      ? link.act({ t: "capture_auto_start", plan: draft.id, auto })
      : link.act({ t: "capture_start", plan: draft.id, settings: null, points: [], parent: null });
    if (!sent) toast(t("toast.someoneElse"), true);
  };
  const changeAuto = (next: CaptureAuto) => { setAuto(next); saveAuto(next); };
  const autoNum = (k: keyof CaptureAuto, min: number, max: number, step: number, unit: string, scale = 1) => (
    <div className={styles.row} key={k}>
      <div className={styles.main}>
        <div className={styles.name}>{t(`cplan.auto.${k}`)}</div>
        <div className={styles.sub}>{t(`cplan.auto.${k}.hint`)}</div>
      </div>
      <input className="field" type="number" style={{ width: 70 }} aria-label={t(`cplan.auto.${k}`)} min={min} max={max}
        step={step} value={Math.round(auto[k] * scale)}
        onChange={(e) => {
          const v = Number(e.target.value);
          if (Number.isFinite(v)) changeAuto({ ...auto, [k]: Math.min(max, Math.max(min, Math.round(v))) / scale });
        }} />
      <span className={styles.sub} style={{ width: 22 }}>{unit}</span>
    </div>
  );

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
  const small = (label: UiKey, input: React.ReactNode, title?: UiKey) => (
    <label className={styles.sub} style={{ display: "flex", alignItems: "center", gap: 4 }} title={title ? t(title) : undefined}>
      {t(label)}{input}
    </label>
  );
  const counts = { full: 0, sector: 0, none: 0, cut_off: 0 };
  for (const tu of draft.turns) counts[tu.fits] += 1;
  const legsM = draft.path.reduce((s, l) => s + lengthOf(l.points), 0);
  const sweepDeg = (s: [number, number]) => Math.round((((s[1] - s[0]) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI) * DEG);
  const hint: UiKey = tool === "area" ? "cplan.drawArea" : tool === "add" ? "cplan.addHint" : tool === "line" ? "cplan.lineHint"
    : tool === "zigzag" ? "cplan.zigHint" : selLeg != null ? "cplan.legHint" : "cplan.legend";

  return (
    <>
      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} style={{ cursor: tool === "move" ? "default" : "crosshair" }} />
          <div className={`${styles.float} ${styles.legend}`} style={{ left: 10, bottom: 10, right: 56 }}>
            <span>{t(hint)}</span>
          </div>
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        <div className={styles.toggles}>
          <h4>{t("cplan.sec.turns")}</h4>
          <div className={styles.row} style={{ gridColumn: "1 / -1", flexWrap: "wrap" }}>
            <div className={styles.seg}>
              {TOOLS.map((k) => (
                <button key={k} className={tool === k ? styles.on : ""} onClick={() => { setTool(k); setLineDraft([]); }}>
                  {t(`cplan.tool.${k}`)}
                </button>
              ))}
            </div>
            <div className={styles.main}>
              <div className={styles.sub}>
                {t("cplan.legsSummary", { n: draft.path.length, m: Math.round(legsM) })}
                {t("sep")}{t("cplan.turnsSummary", { a: counts.full, b: counts.sector, c: counts.none })}
                {counts.cut_off > 0 && <span className={styles.bad}>{t("cplan.cutOffCount", { n: counts.cut_off })}</span>}
              </div>
              {lanes && <div className={styles.sub}>{t("cplan.lanes", { a: Math.round(lanes[0]), b: Math.round(lanes[1]) })}</div>}
            </div>
          </div>
          <div className={styles.row} style={{ gridColumn: "1 / -1", height: 92, flexDirection: "column", alignItems: "stretch", justifyContent: "center", gap: 8 }}>
            {tool === "line" ? (
              <div className="row" style={{ gap: 8 }}>
                <div className={`${styles.main} ${styles.sub}`}>{t("cplan.lineHint")}{t("sep")}{t("cplan.linePoints", { n: lineDraft.length })}</div>
                <button className={styles.mini} disabled={!lineDraft.length} onClick={() => setLineDraft((l) => l.slice(0, -1))}>{t("cplan.lineUndo")}</button>
                <button className={`${styles.mini} ${styles.on}`} disabled={lineDraft.length < 2} onClick={finishLine}>{t("cplan.lineDone")}</button>
              </div>
            ) : tool === "zigzag" ? (
              <div className="row" style={{ gap: 8 }}>
                <div className={`${styles.main} ${styles.sub}`}>{busy ? "…" : t("cplan.zigHint")}</div>
                {small("cplan.zigSpacing", <input className="field" type="number" style={{ width: 64 }} min={NUMBERS.spacing.min}
                  max={NUMBERS.spacing.max} step={NUMBERS.spacing.step} value={spacing} onChange={(e) => setSpacing(clamp("spacing", Number(e.target.value)))} />)}
              </div>
            ) : leg && selLeg != null ? (<>
              <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                <div className={styles.main} style={{ minWidth: 160 }}>
                  <div className={styles.name}>
                    {t("cplan.leg.title", { n: selLeg + 1, m: draft.path.length })}
                    <span className={styles.sub} style={{ marginLeft: 8 }}>{t("capture.est.path", { m: lengthOf(leg.points).toFixed(1) })}</span>
                  </div>
                  {leg.issue && <div className={`${styles.sub} ${styles.bad}`}>{t(leg.issue === "cut_off" ? "cplan.leg.cut_off" : leg.issue === "zone" ? "cplan.leg.zone" : "cplan.leg.wall")}</div>}
                </div>
                <button className={styles.mini} disabled={selLeg === 0} onClick={() => setLegs(shift(draft.path, selLeg, -1), { leg: selLeg - 1 })}>{t("cplan.leg.earlier")}</button>
                <button className={styles.mini} disabled={selLeg === draft.path.length - 1} onClick={() => setLegs(shift(draft.path, selLeg, 1), { leg: selLeg + 1 })}>{t("cplan.leg.later")}</button>
                <button className={styles.mini} onClick={() => setLegs(draft.path.map((l, i) => (i === selLeg ? reverse(l) : l)), { leg: selLeg })}>{t("cplan.leg.reverse")}</button>
                {selPt != null && selPt > 0 && selPt < leg.points.length - 1 && (
                  <button className={styles.mini} onClick={() => setLegs(splitAt(draft.path, selLeg, selPt), { leg: selLeg + 1 })}>{t("cplan.leg.split")}</button>
                )}
                {selPt != null && leg.points.length > 2 && (
                  <button className={styles.mini} onClick={() => setLegs(draft.path.map((l, i) => (i === selLeg ? removePoint(l, selPt)! : l)), { leg: selLeg })}>{t("cplan.leg.delPoint")}</button>
                )}
                <button className={styles.mini} onClick={() => { setLegs(draft.path.filter((_, i) => i !== selLeg)); select(); }}>{t("cplan.leg.delete")}</button>
              </div>
              <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
                <button className={`${styles.mini} ${leg.photograph ? styles.on : ""}`} aria-pressed={leg.photograph}
                  onClick={() => setLeg({ photograph: !leg.photograph })}>{t("cplan.turn.photograph")}</button>
                {small("cplan.turn.speedShort", <input className="field" type="number" style={{ width: 64 }} min={0.05} max={1} step={0.05}
                  placeholder={String(draft.settings.drive_speed)} aria-label={t("cplan.leg.speed")}
                  value={leg.speed ?? ""} onChange={(e) => setLeg({ speed: e.target.value ? clamp("drive_speed", Number(e.target.value)) : null })} />, "cplan.leg.speed")}
                {small("cplan.leg.hzShort", <input className="field" type="number" style={{ width: 64 }} min={0.5} max={15} step={0.5}
                  placeholder={String(draft.settings.frame_hz)} aria-label={t("cplan.leg.hz")}
                  value={leg.frame_hz ?? ""} onChange={(e) => setLeg({ frame_hz: e.target.value ? clamp("frame_hz", Number(e.target.value)) : null })} />, "cplan.leg.hz")}
              </div>
            </>) : !cur ? (
              <div className={styles.sub}>{t(anything ? "cplan.pickTurn" : "cplan.drawFirst")}</div>
            ) : (<>
              <div className="row" style={{ gap: 8 }}>
                <div className={styles.main}>
                  <div className={styles.name}>
                    {t("cplan.turn.title", { n: (sel ?? 0) + 1 })}
                    <span className={`${styles.sub} ${cur.fits === "none" || cur.fits === "cut_off" ? styles.bad : ""}`} style={{ marginLeft: 8 }}>
                      {cur.fits === "full" ? t("cplan.fits.full") : cur.fits === "cut_off" ? t("cplan.fits.cut_off")
                        : cur.fits === "sector" && cur.sweep ? t("cplan.fits.sector", { deg: sweepDeg(cur.sweep) }) : t("cplan.fits.none")}
                    </span>
                  </div>
                </div>
                <button className={`${styles.mini} ${cur.photograph ? styles.on : ""}`} aria-pressed={cur.photograph}
                  onClick={() => setTurn({ photograph: !cur.photograph })}>{t("cplan.turn.photograph")}</button>
                <button className={styles.mini} onClick={() => {
                  select();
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
                {small("cplan.turn.speedShort", <input className="field" type="number" style={{ width: 64 }} min={0.1} max={0.8} step={0.05}
                  placeholder={String(draft.settings.spin_speed)} aria-label={t("cplan.turn.speed")}
                  value={cur.speed ?? ""} onChange={(e) => setTurn({ speed: e.target.value ? Math.min(0.8, Math.max(0.1, Number(e.target.value))) : null })} />, "cplan.turn.speed")}
                {small("cplan.turn.rounds", <input className="field" type="number" style={{ width: 52 }} min={1} max={5} step={1} value={cur.rounds}
                  onChange={(e) => setTurn({ rounds: Math.min(5, Math.max(1, Math.round(Number(e.target.value)) || 1)) })} />)}
              </div>
            </>)}
          </div>
        </div>
      </div>

      <div className={styles.right}>
        <div className={styles.secHead}>
          <span>{t("cplan.name")}</span>
          <span>{draft.version ? t("cplan.version", { v: draft.version, at: hhmm(draft.saved) }) : t("cplan.notSaved")}
            {dirty && draft.version ? `${t("sep")}${t("cplan.unsaved")}` : ""}</span>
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
              if (handEdited && !confirm(t("cplan.relayoutLoses"))) return;
              layOut(draft.area);
            }}>{busy ? "…" : t("cplan.relayout")}</button>
          </div>
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.keep")}</span></div>
        <div className={styles.card}>
          {num(draft.settings.spin_speed, "spin_speed", "capture.spinSpeed", (v) => setSetting("spin_speed", v),
            t("capture.perTurn", { s: Math.round((2 * Math.PI) / draft.settings.spin_speed) }))}
          {num(draft.settings.drive_speed, "drive_speed", "cplan.driveSpeed", (v) => setSetting("drive_speed", v))}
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
          {sw(draft.settings.lights, "capture.lights", (v) => setSetting("lights", v))}
          {hasDepth && sw(draft.settings.tof, "capture.tof", (v) => setSetting("tof", v))}
          {hasDepth && draft.settings.tof && num(draft.settings.tof_hz, "tof_hz", "capture.tofHz", (v) => setSetting("tof_hz", v))}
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
          <div className={styles.row}><Hint className={styles.hint} more={t("cplan.scheduleRules.more")}>{t("cplan.scheduleRules")}</Hint></div>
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
                    {t("capture.est.size", { gb: gb(est.bytes) })}{t("sep")}{t("capture.est.time", { m: Math.round(est.seconds / 60) })}
                    {t("sep")}{t("capture.est.spins", { n: est.spins })}{t("sep")}{t("capture.est.path", { m: est.path_m })}
                    {est.tof_frames > 0 && <>{t("sep")}{t("capture.est.tof", { n: est.tof_frames.toLocaleString() })}</>}
                  </div>
                  {est.mask_load != null && (
                    <div className={`${styles.sub} ${est.dropped_share ? styles.bad : ""}`}>
                      {t("cplan.est.mask", { pct: Math.round(est.mask_load * 100) })}
                      {est.dropped_share ? `${t("sep")}${t("cplan.est.dropped", { pct: Math.round(est.dropped_share * 100) })}` : ""}
                    </div>
                  )}
                </>
              ) : <div className={styles.sub}>{anything ? "…" : t("cplan.drawFirst")}</div>}
            </div>
          </div>
          <div className={styles.row}>
            <div className={styles.main}>
              <div className={styles.name}>{t("cplan.fc.title")}</div>
              {fc ? (
                <>
                  <div className={styles.sub}>
                    {t("cplan.fc.share", { pct: Math.round(fc.f.share * 100) })}
                    {t("sep")}{t("cplan.fc.cells", { good: fc.f.good.length, weak: fc.f.weak.length, missed: fc.f.missed.length })}
                  </div>
                  {fc.f.lonely.length > 0 && <div className={`${styles.sub} ${styles.bad}`}>{t("cplan.fc.lonely", { n: fc.f.lonely.length })}</div>}
                  {!fcFresh && <div className={styles.sub}>{t("cplan.fc.stale")}</div>}
                  <div className={styles.sub}>{t("cplan.fc.legend")}</div>
                </>
              ) : <div className={styles.sub}>{t("cplan.fc.hint")}</div>}
            </div>
            {fc && <button className="btn" onClick={() => setFcShow(!fcShow)}>{t(fcShow ? "cplan.fc.hide" : "cplan.fc.show")}</button>}
            <button className="btn" disabled={fcBusy || !anything} onClick={() => void runForecast()}>
              {t(fcBusy ? "cplan.fc.busy" : fc ? "cplan.fc.again" : "cplan.fc.run")}
            </button>
          </div>
        </div>

        {!live && !series && (
          <div className={styles.card} style={{ marginTop: 12 }}>
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{t("cplan.auto.title")}</div>
                <Hint className={styles.sub} more={t("cplan.auto.hint.more")}>{t("cplan.auto.hint")}</Hint>
              </div>
            </div>
            {autoNum("target", 30, 100, 5, "%", 100)}
            {autoNum("rounds", 1, 6, 1, "")}
            {autoNum("charge_below", 10, 90, 5, "%")}
            {autoNum("charge_to", 20, 100, 5, "%")}
            <div className={styles.row}>
              <span style={{ flex: 1 }} />
              <button className="btn" disabled={dirty || !draft.version || !!state?.patrol || auto.charge_to <= auto.charge_below}
                title={dirty ? t("cplan.startNeedsSave") : ""} onClick={() => void start(true)}>{t("cplan.auto.start")}</button>
            </div>
          </div>
        )}
        {series && !live && (
          <div className={styles.card} style={{ marginTop: 12 }}>
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{t(`capture.series.phase.${series.phase}`, { b: series.battery ?? "?", to: series.charge_to ?? "?" })}</div>
                <div className={styles.sub}>{seriesLine(series)}</div>
              </div>
              <button className={`btn ${styles.danger}`} onClick={() => { if (!link.act({ t: "capture_stop" })) toast(t("toast.someoneElse"), true); }}>
                {t("capture.stop")}
              </button>
            </div>
          </div>
        )}
        {live ? (
          <div className={styles.card} style={{ marginTop: 12 }}>
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{t(`capture.phase.${live.phase}`)}</div>
                <div className={styles.sub}>
                  {t("capture.banner.line", { n: live.photos, gb: gb(live.bytes), a: live.spins_done, b: live.spins_planned })}
                </div>
                {series && <div className={styles.sub}>{seriesLine(series)}</div>}
              </div>
              <button className={`btn ${styles.danger}`} onClick={() => { if (!link.act({ t: "capture_stop" })) toast(t("toast.someoneElse"), true); }}>
                {t("capture.stop")}
              </button>
            </div>
          </div>
        ) : (
          <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: "wrap" }}>
            <button className="btn" onClick={remove}>{t("cplan.delete")}</button>
            <button className="btn" disabled={!anything} onClick={() => onCopy({
              ...draft, id: `plan-${Date.now().toString(36)}`, version: 0, saved: 0,
              name: t("cplan.copyName", { name: draft.name }), schedule: { ...draft.schedule, enabled: false },
            })}>{t("cplan.copy")}</button>
            <span style={{ flex: 1 }} />
            <button className="btn" disabled={busy || !dirty || !anything || !draft.name.trim()} onClick={save}>
              {t("cplan.save")}
            </button>
            <button className="btn primary" disabled={dirty || !draft.version || !!state?.patrol} title={dirty ? t("cplan.startNeedsSave") : ""}
              onClick={() => void start()}>{t("cplan.start")}</button>
          </div>
        )}
        {state?.patrol && <p className={styles.hint} style={{ margin: "8px 4px" }}>{note({ code: "patrol_running", params: {} })}</p>}
      </div>
    </>
  );
}
