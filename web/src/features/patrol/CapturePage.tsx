import { NumberInput } from "../../ui/NumberInput";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/rest";
import type {
  CaptureEstimate, CapturePlan, CaptureRun, CaptureSettings, PatrolCoverageCells, PatrolTrack,
} from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { useCaps, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import type { PaintCover, PaintLeg, PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import { usePatrol } from "./patrolState";
import { nextStart, shortWhen } from "./logic";
import { newPlan, PlanEditor } from "./PlanEditor";
import styles from "./patrol.module.css";

const ESTIMATE_MS = 400; // settings settle this long before the estimate is asked for
const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const gb = (bytes: number) => (bytes / 1e9).toFixed(bytes < 1e9 ? 2 : 1);
const PLAN = "plan"; // the list's first item: where the next capture will turn
const CPLAN = "cplan:"; // a capture plan in the list: this and its id

/** Numbers the settings take, with their limits (as protocol.py's CaptureSettings). */
const NUMBERS = {
  spin_every_m: { min: 0.3, max: 10, step: 0.1 },
  spin_speed: { min: 0.1, max: 0.8, step: 0.05 },
  frame_hz: { min: 0.5, max: 15, step: 0.5 },
  clear_views: { min: 1, max: 12, step: 1 },
  clear_within_m: { min: 0.5, max: 3, step: 0.1 },
  sharp_min: { min: 0, max: 1, step: 0.05 },
  tof_hz: { min: 1, max: 10, step: 1 },
} as const;
type NumberKey = keyof typeof NUMBERS;

function outcomeKey(run: CaptureRun): { key: UiKey; tone: string } {
  switch (run.outcome) {
    case "completed": return { key: "capture.outcome.completed", tone: styles.go! };
    case "running": return { key: "capture.outcome.running", tone: styles.blue! };
    case "stopped": return { key: "capture.outcome.stopped", tone: styles.orange! };
    case "skipped": return { key: "capture.outcome.skipped", tone: styles.warn! };
    case "missed": return { key: "capture.outcome.missed", tone: styles.warn! };
    default: return { key: "capture.outcome.aborted", tone: styles.orange! };
  }
}

/** Capture runs: drive a route only to photograph it for a 3D reconstruction, with every setting on screen, what
 * it will come to, and afterwards which surfaces are photographed clearly and where to turn again. */
export function CapturePage({ start: first }: { start?: string | null }) {
  const { t, note } = useI18n();
  const hasDepth = useFeature("depth_camera");
  const toast = useToast();
  const link = useLink();
  const { state } = useRobot();
  const caps = useCaps();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const pd = usePatrol();
  const [defaults, setDefaults] = useState<CaptureSettings | null>(null);
  const [settings, setSettings] = useState<CaptureSettings | null>(null);
  const [runs, setRuns] = useState<CaptureRun[]>([]);
  const [canBuild, setCanBuild] = useState(false);
  const [plans, setPlans] = useState<CapturePlan[]>([]);
  const [fresh, setFresh] = useState<CapturePlan | null>(null); // a new plan not saved yet
  const [extra, setExtra] = useState<{ plan: string; points: [number, number][] } | null>(null); // re-shoot points to add
  const [est, setEst] = useState<CaptureEstimate | null | "none">(null);
  const [selId, setSelId] = useState<string>(first ?? PLAN);
  const [cells, setCells] = useState<PatrolCoverageCells | null>(null);
  const [track, setTrack] = useState<PatrolTrack | null>(null);
  const [busy, setBusy] = useState(false);
  const live = state?.capture ?? null;

  const load = () => void api.captureInfo().then((info) => {
    if (!info) return;
    setDefaults(info.defaults);
    setSettings((s) => s ?? info.defaults);
    setRuns(info.runs);
    setPlans(info.plans);
    setCanBuild(info.can_build);
  });
  useEffect(load, []);
  const building = runs.some((r) => r.build?.state === "running");
  useEffect(() => { // a scene being made: its progress is written by the build command, every minute or so
    if (!building) return;
    const id = setInterval(load, 30000);
    return () => clearInterval(id);
  }, [building]);
  const runKey = `${live?.run ?? ""}|${live?.phase ?? ""}`;
  const was = useRef(runKey);
  useEffect(() => { // a capture started, moved on or ended: its record changed
    if (was.current !== runKey) load();
    was.current = runKey;
  }, [runKey]);

  // the estimate, once the settings settle
  useEffect(() => {
    if (!settings || !settings.route) return;
    let gone = false;
    const timer = window.setTimeout(() => {
      void api.captureEstimate(settings).then((e) => { if (!gone) setEst(e ?? "none"); });
    }, ESTIMATE_MS);
    return () => { gone = true; window.clearTimeout(timer); };
  }, [settings]);

  useEffect(() => { // re-shoot points are added once, as the plan opens
    if (extra && selId !== CPLAN + extra.plan) setExtra(null);
  }, [selId]); // eslint-disable-line react-hooks/exhaustive-deps
  const mapPlans = plans.filter((p) => p.map_id === map?.map_id);
  const plan = !selId.startsWith(CPLAN) ? null
    : fresh && CPLAN + fresh.id === selId ? fresh : mapPlans.find((p) => CPLAN + p.id === selId) ?? null;
  const run = selId === PLAN || plan ? null : runs.find((r) => r.id === selId) ?? null;
  useEffect(() => {
    setCells(null);
    setTrack(null);
    if (!run || run.outcome === "running") return;
    let gone = false; // another run was chosen before the answers came
    void api.captureCells(run.id).then((got) => { if (!gone) setCells(got); });
    void api.captureTrack(run.id).then((got) => { if (!gone) setTrack(got); });
    return () => { gone = true; };
  }, [run?.id, run?.outcome, run?.quality?.clear]); // eslint-disable-line react-hooks/exhaustive-deps

  const cover = useMemo<PaintCover | null>(() => (cells && cells.target.length
    ? { cell: cells.cell, target: cells.target, covered: new Set(cells.covered.map(([i, j]) => `${i},${j}`)) }
    : null), [cells]);
  const route = pd.routes.find((r) => r.id === (run?.route ?? settings?.route));
  const stops: PaintStop[] = [
    ...(run ? [] : (route?.stops ?? []).map((s, i) => ({ x: s.x, y: s.y, text: String(i + 1), color: "#8e8e93", label: s.name }))),
    ...(run
      ? (run.quality?.respins ?? []).map(([x, y]) => ({ x, y, text: "↻", color: "#ff9f0a" }))
      : (est && est !== "none" ? est.places : []).map(([x, y]) => ({ x, y, text: "↻", color: "#3aa0d8" }))),
    ...(run?.missed_turns ?? []).map((m) => ({ x: m.x, y: m.y, text: "✕", color: "#ff453a" })), // turns it could not make
  ];
  const legs: PaintLeg[] = track && track.points.length > 1 ? [{ points: track.points.map((p) => [p.x, p.y]), kind: "driven" }] : [];
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops, legs, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), cover, looks: [], quietZones: !!cover,
      pose: null, labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
  });

  if (!settings || !defaults) return <div className={styles.body}><p className={styles.empty}>…</p></div>;

  const set = <K extends keyof CaptureSettings>(k: K, v: CaptureSettings[K]) => setSettings((s) => (s ? { ...s, [k]: v } : s));
  const num = (k: NumberKey, label: UiKey, sub?: string) => (
    <div className={styles.row}>
      <div className={styles.main}>
        <div className={styles.name}>{t(label)}</div>
        {sub && <div className={styles.sub}>{sub}</div>}
      </div>
      <NumberInput style={{ width: 84 }} label={t(label)} lo={NUMBERS[k].min} hi={NUMBERS[k].max} step={NUMBERS[k].step}
        value={settings[k]} onSave={(v) => set(k, v)} />
    </div>
  );
  const toggle = (k: "spin_at_stops" | "skip_still" | "lights" | "tof", label: UiKey) => (
    <div className={styles.row}>
      <div className={styles.main}><div className={styles.name}>{t(label)}</div></div>
      <button className={`${styles.switch} ${settings[k] ? styles.on : ""}`} role="switch" aria-checked={settings[k]}
        aria-label={t(label)} onClick={() => set(k, !settings[k])} />
    </div>
  );
  const cameras = caps?.cameras ?? [];
  const fps = est && est !== "none" ? est.fps : 8.8;

  const start = (points: [number, number][] = [], parent: string | null = null, from?: CaptureRun) => {
    const own = from?.plan ? plans.find((p) => p.id === from.plan)?.settings : undefined; // a plan's run: its settings
    const s = from ? { ...(own ?? settings), route: from.route } : settings;
    if (link.act({ t: "capture_start", plan: null, settings: s, points, parent })) {
      setSelId(PLAN);
    } else toast(t("toast.someoneElse"), true);
  };
  const workOut = () => {
    if (!run) return;
    setBusy(true);
    void api.captureQuality(run.id, settings).then((r) => {
      setBusy(false);
      if (r) setRuns((rs) => rs.map((x) => (x.id === r.id ? r : x)));
      else toast(t("toast.zoneSaveFailed"), true);
    });
  };

  const q = run?.quality;
  return (
    <div className={styles.body}>
      <div className={styles.left}>
        <button className={`${styles.item} ${selId === PLAN ? styles.on : ""}`} onClick={() => setSelId(PLAN)}>
          <div className={styles.itemTitle}>{t("capture.plan")}</div>
          {est && est !== "none" && <div className={styles.itemSub}>{t("capture.est.spins", { n: est.spins })}</div>}
        </button>
        <div className={styles.group}>{t("cplan.plans")}</div>
        {[...mapPlans, ...(fresh && !mapPlans.some((p) => p.id === fresh.id) ? [fresh] : [])].map((p) => {
          const next = p.version ? nextStart(p.schedule) : null;
          return (
            <button key={p.id} className={`${styles.item} ${CPLAN + p.id === selId ? styles.on : ""}`} onClick={() => setSelId(CPLAN + p.id)}>
              <div className={styles.itemTitle}>{p.name || "—"}</div>
              <div className={styles.itemSub}>
                {p.version ? t("cplan.itemSub", { v: p.version, n: p.turns.filter((x) => x.fits === "full" || x.fits === "sector").length }) : t("cplan.notSaved")}
              </div>
              {next && <span className={`${styles.chip} ${styles.blue}`}>{t("cplan.itemNext", { at: shortWhen(next) })}</span>}
            </button>
          );
        })}
        {map && !fresh && (
          <button className={styles.add} onClick={() => {
            const p = newPlan(map.map_id, t("cplan.newName", { n: mapPlans.length + 1 }), defaults);
            setFresh(p);
            setSelId(CPLAN + p.id);
          }}>{t("cplan.new")}</button>
        )}
        <div className={styles.group}>{t("capture.runs")}</div>
        {runs.map((r) => {
          const c = outcomeKey(r);
          return (
            <button key={r.id} className={`${styles.item} ${r.id === selId ? styles.on : ""}`} onClick={() => setSelId(r.id)}>
              <div className={styles.itemTitle}>
                {`${Number(r.id.slice(4, 6))}/${Number(r.id.slice(6, 8))} ${hhmm(r.started)}`}{" "}
                <small>{r.name}{r.parent ? `${t("paren", { x: t("capture.reshootTag") })}` : ""}{r.merged.length ? `${t("sep")}${t("capture.mergedTag", { n: r.merged.length })}` : ""}{r.trigger === "schedule" ? `${t("sep")}${t("capture.trigger.schedule")}` : ""}</small>
              </div>
              {r.outcome !== "skipped" && r.outcome !== "missed" && (
                <div className={styles.itemSub}>
                  {t("capture.result.photos", { n: r.photos, gb: gb(r.bytes), a: r.spins_done, b: r.spins_planned })}
                  {r.quality && r.quality.targets ? `${t("sep")}${Math.round((r.quality.clear / r.quality.targets) * 100)}%` : ""}
                </div>
              )}
              <span className={`${styles.chip} ${c.tone}`}>{t(c.key)}{r.note ? `${t("colon")}${note(r.note)}` : ""}</span>
            </button>
          );
        })}
        {!runs.length && <p className={styles.empty}>{t("capture.none")}</p>}
      </div>

      {plan ? (
        <PlanEditor key={plan.id} initial={plan} extraTurns={extra?.plan === plan.id ? extra.points : undefined}
          onCopy={(p) => {
            setFresh(p);
            setSelId(CPLAN + p.id);
          }}
          onSaved={(p) => {
            setPlans((ps) => [...ps.filter((x) => x.id !== p.id), p]);
            if (fresh?.id === p.id) setFresh(null);
          }}
          onDeleted={(id) => {
            setPlans((ps) => ps.filter((x) => x.id !== id));
            if (fresh?.id === id) setFresh(null);
            setSelId(PLAN);
          }} />
      ) : (<>
      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} />
          <div className={`${styles.float} ${styles.legend}`} style={{ left: 10, bottom: 10 }}>
            <span>{t(run ? "capture.legend" : "capture.planLegend")}</span>
          </div>
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        {run && (
          <div className={styles.toggles}>
            <h4>{run.name}{run.parent ? `${t("paren", { x: t("capture.reshootTag") })}` : ""}{run.merged.length ? `${t("sep")}${t("capture.mergedTag", { n: run.merged.length })}` : ""}</h4>
            <div className={styles.row} style={{ gridColumn: "1 / -1" }}>
              {run.outcome === "skipped" || run.outcome === "missed" ? (
                <div className={styles.main}>
                  <div className={styles.name}>{t(outcomeKey(run).key)}</div>
                  {run.note && <div className={styles.sub}>{note(run.note)}</div>}
                </div>
              ) : (<>
              <div className={styles.main}>
                <div className={styles.name}>
                  {t("capture.result.photos", { n: run.photos, gb: gb(run.bytes), a: run.spins_done, b: run.spins_planned })}
                </div>
                {run.spins_missed > 0 && <div className={styles.sub}>{t("capture.result.missed", { n: run.spins_missed })}
                  {run.missed_turns.length > 0 && ` (${[...new Set(run.missed_turns.map((m) => t(m.reason === "no_way" ? "capture.miss.noWay" : m.reason === "spin_blocked" ? "capture.miss.blocked" : "capture.miss.other")))].join("、")})`}</div>}
                {run.summary && (
                  <div className={styles.sub}>
                    {t("capture.sum.usable", { n: run.summary.usable.toLocaleString() })}
                    {t("sep")}{t("capture.sum.blurred", { pct: Math.round(run.summary.blurred * 100) })}
                    {t("sep")}{t("capture.sum.masked", { pct: Math.round(run.summary.masked * 100) })}
                    {run.summary.dark != null && <>{t("sep")}{t("capture.sum.dark", { pct: Math.round(run.summary.dark * 100) })}</>}
                  </div>
                )}
                {run.summary && run.summary.dark != null && run.summary.dark > 0.2 && <div className={`${styles.sub} ${styles.bad}`}>{t("capture.sum.tooDark")}</div>}
                {run.dropped > 0 && <div className={styles.sub}>{t("capture.result.dropped", { n: run.dropped })}</div>}
                {run.tof_frames > 0 && <div className={styles.sub}>{t("capture.result.tof", { n: run.tof_frames.toLocaleString() })}</div>}
                {q && q.targets ? (
                  <>
                    <div className={styles.sub}>{t("capture.result.clear", { pct: Math.round((q.clear / q.targets) * 100) })}
                      {run.summary?.forecast != null && `${t("sep")}${t("capture.sum.forecast", { pct: Math.round(run.summary.forecast * 100) })}`}</div>
                    {q.blind.length > 0 && <div className={styles.sub}>{t("capture.result.unclear", { n: q.blind.length })}</div>}
                  </>
                ) : <div className={styles.sub}>{t("capture.result.noQuality")}</div>}
                {run.build && (
                  <div className={`${styles.sub} ${run.build.state === "failed" ? styles.bad : ""}`}>
                    {run.build.state === "running" ? t("capture.build.running", {
                      stage: run.build.stage, h: ((Date.now() / 1000 - run.build.started) / 3600).toFixed(1) })
                      : run.build.state === "done" ? t("capture.build.done", { file: (run.build.usdz ?? "").split("/").pop() ?? "" })
                      : t("capture.build.failed", { stage: run.build.stage, detail: run.build.detail })}
                  </div>
                )}
              </div>
              {canBuild && run.outcome !== "running" && run.build?.state !== "running" && (
                <button className="btn" onClick={() => void api.captureBuild(run.id).then((r) => {
                  toast(t(r ? "capture.build.sent" : "capture.build.notSent"), !r);
                  setTimeout(load, 3000);
                })}>{t("capture.build.button")}</button>
              )}
              {q && q.respins.length > 0 && run.plan && plans.some((p) => p.id === run.plan) && (
                <button className="btn" onClick={() => {
                  setExtra({ plan: run.plan!, points: q.respins });
                  setSelId(CPLAN + run.plan);
                }}>{t("cplan.addRespins", { n: q.respins.length })}</button>
              )}
              {q && q.respins.length > 0 && (
                <button className="btn primary" disabled={!!live || run.outcome === "running"}
                  onClick={() => start(q.respins, run.id, run)}>{t("capture.reshoot", { n: q.respins.length })}</button>
              )}
              </>)}
            </div>
          </div>
        )}
      </div>

      <div className={styles.right}>
        <div className={styles.secHead}><span>{t("capture.route")}</span></div>
        <div className={styles.card}>
          <div className={styles.row}>
            <select className="field" style={{ flex: 1 }} aria-label={t("capture.route")} value={settings.route}
              onChange={(e) => set("route", e.target.value)}>
              {pd.routes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </div>
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.drive")}</span></div>
        <div className={styles.card}>
          {num("spin_every_m", "capture.spinEvery")}
          {toggle("spin_at_stops", "capture.spinAtStops")}
          {num("spin_speed", "capture.spinSpeed", t("capture.perTurn", { s: Math.round((2 * Math.PI) / settings.spin_speed) }))}
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.keep")}</span></div>
        <div className={styles.card}>
          {num("frame_hz", "capture.frameHz", t("capture.camFps", { n: fps }))}
          <div className={styles.row}>
            <div className={styles.main}><div className={styles.name}>{t("capture.cameras")}</div></div>
            {cameras.map((c) => {
              const on = settings.cameras.includes(c.id);
              return (
                <button key={c.id} className={`${styles.mini} ${on ? styles.on : ""}`} aria-pressed={on}
                  onClick={() => {
                    const next = on ? settings.cameras.filter((x) => x !== c.id) : [...settings.cameras, c.id];
                    if (next.length) set("cameras", next);
                  }}>{t(c.role === "back" ? "capture.cam.back" : "capture.cam.front")}</button>
              );
            })}
          </div>
          {toggle("skip_still", "capture.skipStill")}
          {toggle("lights", "capture.lights")}
          {hasDepth && toggle("tof", "capture.tof")}
          {hasDepth && settings.tof && num("tof_hz", "capture.tofHz")}
        </div>

        <div className={styles.secHead}><span>{t("capture.sec.clear")}</span></div>
        <div className={styles.card}>
          {num("clear_views", "capture.clearViews")}
          {num("clear_within_m", "capture.clearWithin")}
          {num("sharp_min", "capture.sharpMin")}
          {run && run.outcome !== "running" && (
            <div className={styles.row}>
              <button className={styles.mini} disabled={busy} onClick={workOut}>{busy ? "…" : t("capture.applyClear")}</button>
            </div>
          )}
        </div>
        <p className={styles.hint} style={{ margin: "8px 4px" }}>{t("capture.fixed")}</p>

        <div className={styles.secHead}><span>{t("capture.sec.estimate")}</span></div>
        <div className={styles.card}>
          <div className={styles.row}>
            <div className={styles.main}>
              {est === "none" ? <div className={styles.sub}>{t("capture.est.none")}</div> : est ? (
                <>
                  <div className={styles.name}>
                    {t("capture.est.photos", { n: est.photos.toLocaleString() })}
                    {est.patrol_photos ? t("paren", { x: t("capture.est.times", { x: Math.round(est.photos / est.patrol_photos) }) }) : ""}
                  </div>
                  <div className={styles.sub}>
                    {t("capture.est.size", { gb: gb(est.bytes) })}{t("sep")}{t("capture.est.time", { m: Math.round(est.seconds / 60) })}
                    {t("sep")}{t("capture.est.spins", { n: est.spins })}{t("sep")}{t("capture.est.path", { m: est.path_m })}
                    {est.tof_frames > 0 && <>{t("sep")}{t("capture.est.tof", { n: est.tof_frames.toLocaleString() })}</>}
                  </div>
                </>
              ) : <div className={styles.sub}>…</div>}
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
          <div className="row" style={{ marginTop: 12, gap: 8 }}>
            <button className="btn" onClick={() => setSettings({ ...defaults, route: settings.route })}>{t("capture.defaults")}</button>
            <span style={{ flex: 1 }} />
            <button className="btn primary" disabled={!settings.route || est === "none" || !!state?.patrol}
              onClick={() => start()}>{t("capture.start")}</button>
          </div>
        )}
      </div>
      </>)}
    </div>
  );
}
