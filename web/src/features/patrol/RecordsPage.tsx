import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/rest";
import type { PatrolAnnotation, PatrolChange, PatrolLook, PatrolCoverageCells, PatrolFinding, PatrolRun, PatrolSeen, PatrolTrack, Pose, SentrySession, GuardSession } from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { PeriodReport, ReportButtons } from "../reports/Reports";
import { useMapState } from "../map/mapState";
import type { PaintCover, PaintLeg, PaintLook, PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import { GuardRecord } from "../guard/GuardRecord";
import { SentryRecord } from "../sentry/SentryRecord";
import { BeforeAfter, CompareView } from "./BeforeAfter";
import { pairOfChange, pairOfSeen, type Pair } from "./compare";
import { BUILTIN_EVENTS, isBuiltinEvent, lookAsker } from "./events";
import { missedStops, outcomeOf } from "./logic";
import { usePatrol } from "./patrolState";
import styles from "./patrol.module.css";

const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const hhmmss = (t: number) => new Date(t * 1000).toTimeString().slice(0, 8);
const mss = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

const FINDING_COLOR: Record<PatrolFinding["kind"], string> = {
  obstacle: "#ff453a", person: "#3aa0d8", stuck: "#ff9f0a", detour: "#ff9f0a",
};
const CHANGE_COLOR: Record<PatrolChange["kind"], string> = { new: "#ff9f0a", gone: "#64d2ff", look: "#ffd60a" };
const CHANGE_MARK: Record<PatrolChange["kind"], string> = { new: "+", gone: "−", look: "≈" };

/** Candidates stay gray until the next run sees them too. */
const findingColor = (f: PatrolFinding) => (f.stage === "candidate" ? "#8e8e93" : FINDING_COLOR[f.kind]);

export function outcomeChip(run: PatrolRun): { key: UiKey; n?: number; tone: string } {
  const missing = missedStops(run).length;
  switch (outcomeOf(run)) {
    case "completed": return { key: "patrol.outcome.completed", tone: styles.go! };
    case "incomplete": return { key: "patrol.outcome.incomplete", n: missing, tone: styles.orange! };
    case "running": return { key: "patrol.outcome.running", tone: styles.blue! };
    case "aborted": return { key: "patrol.outcome.aborted", tone: styles.orange! };
    case "skipped": return { key: "patrol.outcome.skipped", tone: "" };
    default: return { key: "patrol.outcome.missed", tone: "" };
  }
}

const COVER_POLL_MS = 3000; // a run being driven: its coverage fills in

/** The look points a run photographed, from its frames: where the robot stood and which ways it faced. */
export function looksOf(track: PatrolTrack | null): PaintLook[] {
  const by = new Map<number, PatrolTrack["frames"]>();
  for (const f of track?.frames ?? []) if (f.look != null) by.set(f.look, [...(by.get(f.look) ?? []), f]);
  return [...by.values()].map((fs) => ({
    x: fs.reduce((a, f) => a + f.x, 0) / fs.length,
    y: fs.reduce((a, f) => a + f.y, 0) / fs.length,
    yaws: fs.filter((f) => f.camera === "front").map((f) => f.yaw),
    back: fs.some((f) => f.camera === "back"),
  }));
}

/** What agents said about one stop or finding: verdict, severity and their one-line note. */
function Verdicts({ items }: { items: PatrolAnnotation[] }) {
  const { t } = useI18n();
  return items.map((a) => (
    <div key={a.by} className={`${styles.ai} ${a.verdict === "abnormal" ? styles.aiBad : ""}`}
      title={`${a.by}${t("sep")}${hhmmss(a.at)}`}>
      <b>AI</b>
      <span>
        {t(`patrol.ai.${a.verdict}`)}{a.severity ? `${t("sep")}${t(`patrol.ai.sev.${a.severity}`)}` : ""}
        {a.note ? `${t("colon")}${a.note}` : ""}
      </span>
    </div>
  ));
}

/** The closer looks taken at one stop or finding: who asked, how it went, why, and the photos. */
function Looks({ items, runId, caption, onPhoto }: {
  items: PatrolLook[]; runId: string; caption: string; onPhoto: (name: string, caption: string) => void;
}) {
  const { t } = useI18n();
  return items.map((lk) => {
    const who = lookAsker(lk.event);
    const name = "agent" in who ? who.agent
      : isBuiltinEvent(who.event) ? t(BUILTIN_EVENTS[who.event]) : who.event;
    return (
      <div key={lk.at} className={styles.look}>
        <div className={styles.sub}>
          <b>{t("patrol.look.title")}</b>{t("sep")}{t("patrol.look.by", { who: name })}{t("sep")}{t(`patrol.look.outcome.${lk.outcome}`)}
          {lk.note ? `${t("colon")}${lk.note}` : ""}
        </div>
        {lk.photos.length > 0 && (
          <div className={styles.thumbs}>
            {lk.photos.map((p) => (
              <button key={p} className={styles.thumb} onClick={(e) => { e.stopPropagation(); onPhoto(p, `${caption}${t("sep")}${t("patrol.look.title")}`); }}>
                <img src={api.patrolPhoto(runId, p)} alt={`${caption} ${p}`} loading="lazy" />
              </button>
            ))}
          </div>
        )}
      </div>
    );
  });
}

/** Where the robot was at time t, from the track (linear between points). */
function poseAt(track: PatrolTrack | null, t: number): Pose | null {
  const pts = track?.points ?? [];
  if (!pts.length) return null;
  let i = pts.findIndex((p) => p.t >= t);
  if (i <= 0) i = i < 0 ? pts.length - 1 : 0;
  const b = pts[i]!, a = pts[Math.max(0, i - 1)]!;
  const k = b.t > a.t ? Math.min(1, Math.max(0, (t - a.t) / (b.t - a.t))) : 1;
  return [a.x + (b.x - a.x) * k, a.y + (b.y - a.y) * k, k < 0.5 ? a.yaw : b.yaw];
}

/** Patrol records: each run by day, the path it drove, how each stop went, what it found, and a replay. `start`: a run's id, or
 *  "sentry:<id>" or "guard:<id>", to begin with. */
/** When it ended, with the day when that is another one. */
function endOf(from: number, to: number): string {
  const [a, b] = [new Date(from * 1000), new Date(to * 1000)];
  return a.toDateString() === b.toDateString() ? hhmm(to) : `${b.getMonth() + 1}/${b.getDate()} ${hhmm(to)}`;
}

export function RecordsPage({ start: first = null }: { start?: string | null }) {
  const { t, note } = useI18n();
  const toast = useToast();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const pd = usePatrol();
  const [selId, setSelId] = useState<string | null>(first);
  const [big, setBig] = useState<{ src: string; caption: string } | null>(null);
  const [cmp, setCmp] = useState<string | null>(null); // the change or the stop's photo looked at large
  const [track, setTrack] = useState<PatrolTrack | null>(null);
  const [cells, setCells] = useState<PatrolCoverageCells | null>(null);
  const [showCover, setShowCover] = useState(true);
  const [at, setAt] = useState<number | null>(null);
  const [sentries, setSentries] = useState<SentrySession[]>([]); // the sentry's stretches, listed with the runs
  const { markSeen } = pd;
  const [guards, setGuards] = useState<GuardSession[]>([]); // the guard's watches, listed with them
  useEffect(() => { void api.sentrySessions().then((got) => { if (got) setSentries(got); }); }, [pd.runs.length]);
  useEffect(() => { void api.guardSessions().then((got) => { if (got) setGuards(got); }); }, [pd.runs.length]);
  const sentrySel = selId?.startsWith("sentry:") ? sentries.find((x) => `sentry:${x.id}` === selId) ?? null : null;
  const guardSel = selId?.startsWith("guard:") ? guards.find((x) => `guard:${x.id}` === selId) ?? null : null;

  useEffect(markSeen, [markSeen]); // looking at the records clears the mark on the records button

  // what was asked for is not here yet: nothing, rather than another run's record
  const waiting = !!selId?.includes(":") && !sentrySel && !guardSel;
  const run = waiting ? null : pd.runs.find((r) => r.id === selId) ?? pd.runs[0] ?? null;
  // on a phone the record is under the list: go to the one opened
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (selId && !waiting && window.matchMedia("(max-width: 900px)").matches) body.current?.children[1]?.scrollIntoView({ block: "start" });
  }, [selId, waiting]);
  const drove = !!run && run.outcome !== "skipped" && run.outcome !== "missed";
  useEffect(() => {
    setTrack(null);
    setAt(null);
    if (!run || !drove) return;
    let gone = false; // another run was chosen before the answer came
    void api.patrolTrack(run.id).then((got) => { if (!gone) setTrack(got); });
    return () => { gone = true; };
  }, [run?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const live = run?.outcome === "running";
  const hasCover = !!run && (live || !!run.coverage);
  useEffect(() => {
    setCells(null);
    if (!run || !hasCover) return;
    let gone = false;
    const load = () => void api.patrolCoverage(run.id).then((c) => { if (!gone && c) setCells(c); });
    load();
    const timer = live ? window.setInterval(load, COVER_POLL_MS) : undefined;
    return () => { gone = true; window.clearInterval(timer); };
  }, [run?.id, live, hasCover]); // eslint-disable-line react-hooks/exhaustive-deps

  const cover = useMemo<PaintCover | null>(() => (cells && showCover
    ? { cell: cells.cell, target: cells.target, covered: new Set(cells.covered.map(([i, j]) => `${i},${j}`)) }
    : null), [cells, showCover]);
  const looks = useMemo(() => looksOf(track), [track]);

  const days = new Map<string, PatrolRun[]>();
  for (const r of pd.runs) days.set(r.id.slice(0, 8), [...(days.get(r.id.slice(0, 8)) ?? []), r]);
  const sentryDays = new Map<string, SentrySession[]>();
  for (const x of sentries) sentryDays.set(x.id.slice(0, 8), [...(sentryDays.get(x.id.slice(0, 8)) ?? []), x]);
  const guardDays = new Map<string, GuardSession[]>();
  for (const x of guards) guardDays.set(x.id.slice(0, 8), [...(guardDays.get(x.id.slice(0, 8)) ?? []), x]);
  const dayKeys = [...new Set([...days.keys(), ...sentryDays.keys(), ...guardDays.keys()])].sort().reverse();
  const dayLabel = (key: string) => {
    const d = new Date(Number(key.slice(0, 4)), Number(key.slice(4, 6)) - 1, Number(key.slice(6, 8)));
    return `${d.getMonth() + 1}/${d.getDate()} (${t(`day.${(d.getDay() + 6) % 7}` as UiKey)})`;
  };
  const place = (name: string) => name || t("patrol.dock");
  const kindMark = (k: PatrolFinding["kind"]) =>
    k === "obstacle" ? "!" : k === "person" ? t("patrol.mark.person") : k === "stuck" ? t("patrol.mark.stuck") : t("patrol.mark.detour");

  // the front camera on the way (older runs kept those photos on the track points); the back one beside it
  const photos = useMemo(() => {
    const front = (track?.frames ?? []).filter((f) => f.camera === "front" && f.photo);
    return front.length ? front.map((f) => ({ t: f.t, photo: f.photo })) : (track?.points ?? []).filter((p) => p.photo);
  }, [track]);
  const backs = useMemo(() => (track?.frames ?? []).filter((f) => f.camera === "back" && f.photo), [track]);
  const start = run?.started ?? 0;
  const end = run?.ended ?? (track?.points.at(-1)?.t ?? start);
  const now = at ?? start;
  const frame = photos.length ? photos.reduce((b, p) => (Math.abs(p.t - now) < Math.abs(b.t - now) ? p : b)) : null;
  const back = frame && backs.length ? backs.reduce((b, p) => (Math.abs(p.t - frame.t) < Math.abs(b.t - frame.t) ? p : b)) : null;
  const marker = at != null ? poseAt(track, at) : null;
  const pct = (t0: number) => `${((t0 - start) / Math.max(1, end - start)) * 100}%`;

  const stops: PaintStop[] = [
    ...(run?.stops ?? []).map((s, i) => ({
      x: s.x, y: s.y, label: `${i + 1} ${s.name}`,
      text: s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : String(i + 1),
      color: s.state === "reached" ? "#1f9d47" : s.state === "skipped" ? "#ff453a" : "#8e8e93",
    })),
    ...(run?.findings ?? []).filter((f) => !f.normal).map((f) => ({
      x: f.x, y: f.y, text: kindMark(f.kind), color: findingColor(f),
    })),
    ...(run?.changes ?? []).filter((c) => !c.normal).map((c) => ({
      x: c.x, y: c.y, text: CHANGE_MARK[c.kind], color: CHANGE_COLOR[c.kind],
    })),
  ];
  const legs: PaintLeg[] = track && track.points.length > 1 ? [{ points: track.points.map((p) => [p.x, p.y]), kind: "driven" }] : [];
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, stops, legs, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), cover, looks: showCover ? looks : [], quietZones: !!cover,
      pose: marker, labels: true, dpr, font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
  });

  const changeNormal = (c: PatrolChange) => {
    if (!run) return;
    void api.changeNormal(run.id, c.id).then((r) => { if (r) { pd.reload(); setCmp(null); } else toast(t("toast.zoneSaveFailed"), true); });
  };
  const nearStop = (c: PatrolChange) => {
    const s = run?.stops.reduce<{ name: string; d: number } | null>((b, s) => {
      const d = Math.hypot(s.x - c.x, s.y - c.y);
      return !b || d < b.d ? { name: s.name, d } : b;
    }, null);
    return s && s.d <= 3 ? t("patrol.change.near", { name: s.name }) : s ? t("patrol.change.off", { name: s.name, m: Math.round(s.d) }) : "";
  };
  const gone = (name: string) => t("patrol.compare.gone", { name });
  const changePair = (c: PatrolChange) => (run ? pairOfChange(run.id, c, t(`patrol.change.${c.kind}`)) : null);
  const stopName = (id: string) => run?.stops.find((x) => x.id === id)?.name ?? "";
  const saidOf = (x: PatrolSeen) => x.note || x.things.map((y) => (y.what === "new" ? y.name : gone(y.name))).join(t("sep"));
  const stateOf = (x: PatrolSeen) => t(x.said ? `patrol.seen.${x.said}` : x.matters ? "patrol.seen.look" : "patrol.seen.everyday");
  const say = (x: PatrolSeen, said: "real" | "normal") => {
    if (!run) return;
    void api.seenSaid(run.id, x.id, said).then((r) => { if (r) { pd.reload(); setCmp(null); } else toast(t("toast.zoneSaveFailed"), true); });
  };

  const markNormal = (f: PatrolFinding) => {
    if (!run) return;
    void api.markNormal(run.id, f.id).then((r) => { if (r) pd.reload(); else toast(t("toast.zoneSaveFailed"), true); });
  };
  const show = (name: string, caption: string) => { if (run) setBig({ src: api.patrolPhoto(run.id, name), caption }); };

  const large = (() => {
    const c = run?.changes.find((x) => x.id === cmp), x = run?.seen.find((y) => y.id === cmp);
    const pair: Pair | null = c ? changePair(c) : x && run ? pairOfSeen(run.id, x, gone) : null;
    if (!pair) return null;
    if (x) {
      return <CompareView key={cmp} pair={pair} place={stopName(x.stop)} state={stateOf(x)} said={saidOf(x)} marked={x.matters} onClose={() => setCmp(null)} actions={<>
        {x.said !== "real" && <button className="btn primary" onClick={() => say(x, "real")}>{t("patrol.seen.confirm")}</button>}
        {x.said !== "normal" && <button className="btn" onClick={() => say(x, "normal")}>{t("patrol.seen.isNormal")}</button>}
      </>} />;
    }
    const said = run!.annotations.filter((a) => a.target === c!.id).at(-1);
    const state = c!.normal ? t("patrol.normalDone") : said ? t(`patrol.ai.${said.verdict}`) : "";
    return <CompareView key={cmp} pair={pair} place={nearStop(c!)} state={state} said={said?.note || t(`patrol.change.${c!.kind}`)} marked onClose={() => setCmp(null)}
      actions={!c!.normal && <button className="btn" onClick={() => changeNormal(c!)}>{t("patrol.seen.isNormal")}</button>} />;
  })();

  const reached = run ? run.stops.filter((s) => s.state === "reached").length : 0;
  return (
    <div ref={body} className={styles.body}>
      <div className={styles.left}>
        <PeriodReport />
        {dayKeys.map((key) => (
          <div key={key}>
            <div className={styles.group}>{dayLabel(key)}</div>
            {[
              ...(guardDays.get(key) ?? []).map((x) => ({ at: x.started, row: (
              <button key={x.id} className={`${styles.item} ${selId === `guard:${x.id}` ? styles.on : ""}`}
                onClick={() => setSelId(`guard:${x.id}`)}>
                <div className={styles.itemTitle}>{hhmm(x.started)} <small>{t("guard.record.tag")}</small></div>
                <div className={styles.itemSub}>
                  {t("guard.session", { start: hhmm(x.started), end: x.ended ? hhmm(x.ended) : "--:--", n: x.sightings.length,
                    told: x.sightings.filter((g) => g.told).length })}
                </div>
              </button>
            ) })),
              ...(sentryDays.get(key) ?? []).map((x) => ({ at: x.started, row: (
              <button key={x.id} className={`${styles.item} ${selId === `sentry:${x.id}` ? styles.on : ""}`}
                onClick={() => setSelId(`sentry:${x.id}`)}>
                <div className={styles.itemTitle}>{hhmm(x.started)} <small>{t("sentry.record.tag")}</small></div>
                <div className={styles.itemSub}>
                  {t("sentry.session", { start: hhmm(x.started), end: x.ended ? endOf(x.started, x.ended) : "--:--", walks: x.walks.length,
                    events: x.events.length })}
                </div>
              </button>
            ) })),
              ...(days.get(key) ?? []).map((r) => {
              const c = outcomeChip(r);
              const gotTo = r.stops.filter((s) => s.state === "reached").length;
              const found = r.findings.filter((f) => f.stage === "finding" && !f.normal).length;
              const bad = r.annotations.filter((a) => a.verdict === "abnormal").length;
              const changed = r.changes.filter((c) => !c.normal).length;
              return { at: r.started, row: (
                <button key={r.id} className={`${styles.item} ${!sentrySel && !guardSel && r.id === run?.id ? styles.on : ""}`} onClick={() => setSelId(r.id)}>
                  <div className={styles.itemTitle}>{hhmm(r.started)} <small>{r.name}{r.trial ? `${t("paren", { x: t("patrol.trialTag") })}` : ""}{r.onboard ? `${t("paren", { x: t("patrol.onboardTag") })}` : ""}</small></div>
                  {r.outcome !== "skipped" && r.outcome !== "missed" && (
                    <div className={styles.itemSub}>
                      {t("patrol.records.reached", { a: gotTo, b: r.stops.length })}{found ? `${t("sep")}${t("patrol.findings")} ${found}` : ""}
                      {changed ? `${t("sep")}${t("patrol.change.count", { n: changed })}` : ""}
                      {bad ? <span className={styles.aiBadText}>{t("sep")}{t("patrol.ai.listAbnormal", { n: bad })}</span> : null}
                    </div>
                  )}
                  <span className={`${styles.chip} ${c.tone}`}>{t(c.key, { n: c.n ?? 0 })}{r.reason ? `${t("colon")}${note(r.reason)}` : ""}</span>
                </button>
              ) };
            }),
            ].sort((p, q) => q.at - p.at).map((x) => x.row)}
          </div>
        ))}
        {!pd.runs.length && !sentries.length && !guards.length && <p className={styles.empty}>{t("patrol.records.none")}</p>}
      </div>

      {guardSel ? <GuardRecord key={guardSel.id} session={guardSel} /> : sentrySel ? <SentryRecord key={sentrySel.id} session={sentrySel} /> : <>
      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} {...mc.handlers} />
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        {run && drove ? (
          <div className={styles.replay}>
            <div className={styles.frame}>
              {frame?.photo
                ? <img src={api.patrolPhoto(run.id, frame.photo)} alt={t("patrol.replay")} onClick={() => show(frame.photo!, hhmmss(frame.t))} />
                : <span className={styles.hint}>
                  {t(live ? "patrol.replay.live" : run.trail_cleared ? "patrol.replay.cleared" : "patrol.replay.none")}
                </span>}
              {back?.photo && Math.abs(back.t - (frame?.t ?? 0)) < 1.5 && (
                <button className={styles.inset} title={t("cam.rear")} onClick={() => show(back.photo!, `${t("cam.rear")} ${hhmmss(back.t)}`)}>
                  <img src={api.patrolPhoto(run.id, back.photo)} alt={t("cam.rear")} />
                </button>
              )}
            </div>
            <div className={styles.tl}>
              <div className="row">
                <b style={{ fontSize: 17 }}>{t("patrol.replay")}</b>
                <span className={styles.hint}>{hhmmss(now)}</span>
              </div>
              <div className={styles.bar}>
                <input type="range" min={start} max={Math.max(end, start + 1)} step={0.5} value={now} aria-label={t("patrol.replay")}
                  onChange={(e) => setAt(Number(e.target.value))} />
                {run.stops.filter((s) => s.at).map((s) => (
                  <span key={s.id} className={styles.mark} style={{ left: pct(s.at!), background: s.state === "reached" ? "var(--ink-3)" : "#c1272d" }} />
                ))}
                {run.findings.filter((f) => !f.normal).map((f) => (
                  <button key={f.id} className={styles.mark} title={t(`patrol.kind.${f.kind}`)} aria-label={t(`patrol.kind.${f.kind}`)}
                    onClick={() => setAt(f.at)} style={{ left: pct(f.at), background: findingColor(f) }} />
                ))}
              </div>
              <div className={styles.times}><span>{hhmm(start)}</span><span>{hhmm(end)}</span></div>
            </div>
          </div>
        ) : <div style={{ height: 12 }} />}
      </div>

      <div className={styles.right}>
        {run && (
          <>
            <div>
              <div style={{ fontSize: 19, fontWeight: 600 }}>{run.name}{run.trial ? `${t("paren", { x: t("patrol.trialTag") })}` : ""}{run.onboard ? `${t("paren", { x: t("patrol.onboardTag") })}` : ""}</div>
              <div className={styles.hint} style={{ marginTop: 4 }}>
                {t("patrol.records.summary", {
                  when: `${dayLabel(run.id.slice(0, 8))} ${hhmm(run.started)}${run.ended ? `–${hhmm(run.ended)}` : ""}`,
                  dur: run.ended ? mss(run.ended - run.started) : "…", m: run.distance.toFixed(1),
                })}
              </div>
              {run.outcome !== "running" && <ReportButtons path={`run/${run.id}`} label={t("report.run")} />}
              {run.trial && run.outcome === "completed" && run.docked && <div className={styles.hint} style={{ color: "var(--go-ink)", marginTop: 6 }}>{t("patrol.records.trialPassed")}</div>}
              {run.trial && run.outcome !== "completed" && run.outcome !== "running" && <div className={styles.warnText} style={{ marginTop: 6 }}>⚠︎ {t("patrol.records.trialFailed")}</div>}
              {run.baseline && <div className={styles.hint} style={{ marginTop: 6 }}>{t("patrol.baselineRecorded")}</div>}
              {drove && !run.docked && run.ended && <div className={styles.warnText} style={{ marginTop: 6 }}>⚠︎ {t("patrol.records.notDocked")}</div>}
            </div>
            {hasCover && (
              <>
                <div className={styles.secHead}>
                  <span>{t("patrol.cover.title")}</span>
                  <span>{cells && cells.target.length ? `${Math.round((cells.covered.length / cells.target.length) * 100)}%` : "…"}</span>
                </div>
                <div className={styles.card} style={{ padding: "10px 12px" }}>
                  <div className={styles.sub}>
                    {t("patrol.cover.what", { m: run.coverage?.reach ?? 3, n: run.coverage?.frames ?? (track?.frames.length || "…") })}
                  </div>
                  {run.coverage && (run.coverage.looks + run.coverage.looks_missed > 0) && (
                    <div className={styles.sub}>{t("patrol.cover.looks", { a: run.coverage.looks, b: run.coverage.looks + run.coverage.looks_missed })}</div>
                  )}
                  {run.coverage && run.coverage.blind.length > 0 && (
                    <div className={styles.sub}>{t("patrol.cover.blind", { n: run.coverage.blind.length, m: run.coverage.blind[0]!.size.toFixed(1) })}</div>
                  )}
                  <div className="row" style={{ marginTop: 8, justifyContent: "space-between" }}>
                    <span className={styles.sub} style={{ margin: 0 }}>{t("patrol.cover.show")}</span>
                    <button className={`${styles.switch} ${showCover ? styles.on : ""}`} role="switch" aria-checked={showCover}
                      aria-label={t("patrol.cover.show")} onClick={() => setShowCover(!showCover)} />
                  </div>
                </div>
              </>
            )}
            {hasCover && !live && (
              <>
                <div className={styles.secHead}>
                  <span>{t("patrol.change.title")}</span>
                  <span>{run.compared ? t("patrol.change.against", { n: run.compared }) : ""}</span>
                </div>
                <div className={styles.card}>
                  {!run.compared && <div className={styles.sub} style={{ padding: "10px 12px" }}>{t("patrol.change.noRef")}</div>}
                  {run.compared > 0 && run.changes.length === 0 && (
                    <div className={styles.sub} style={{ padding: "10px 12px" }}>{t("patrol.change.none")}</div>
                  )}
                  {run.changes.map((c) => (
                    <div key={c.id} className={styles.row}>
                      <span className={styles.num} style={{ background: c.normal ? "#636366" : CHANGE_COLOR[c.kind], borderRadius: 6 }}>
                        {CHANGE_MARK[c.kind]}
                      </span>
                      <div className={styles.main}>
                        <div className={styles.name}>
                          {t(`patrol.change.${c.kind}`)}{t("sep")}{t("patrol.size", { m: c.size.toFixed(1) })}
                          {c.in_way ? `${t("sep")}${t("patrol.change.inWay")}` : ""}
                          {c.trial ? `${t("sep")}${t("patrol.change.trial")}` : ""}
                          {c.live ? `${t("sep")}${t("patrol.change.live")}` : ""}
                        </div>
                        <div className={styles.sub}>{nearStop(c)}{c.varies ? `${t("sep")}${t("patrol.change.varies")}` : ""}</div>
                        {c.normal && <div className={styles.sub}>{t("patrol.normalDone")}</div>}
                        <Verdicts items={run.annotations.filter((a) => a.target === c.id)} />
                        {changePair(c) ? (
                          <button className={styles.pairOpen} aria-label={t("patrol.compare.open")} onClick={() => setCmp(c.id)}>
                            <BeforeAfter pair={changePair(c)!} small />
                          </button>
                        ) : c.photo && (
                          <button className={styles.thumb} style={{ marginTop: 8 }} onClick={() => show(c.photo!, t(`patrol.change.${c.kind}`))}>
                            <img src={api.patrolPhoto(run.id, c.photo)} alt={t("patrol.change.after")} loading="lazy" />
                          </button>
                        )}
                        {!c.normal && (
                          <button className={styles.mini} style={{ marginTop: 8 }} onClick={() => changeNormal(c)}>{t("patrol.normal")}</button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
            {run.seen.length > 0 && (
              <>
                <div className={styles.secHead}><span>{t("patrol.seen.title")}</span><span>{t("patrol.seen.quiet")}</span></div>
                <div className={styles.card}>
                  {[...run.seen].sort((a, b) => Number(b.matters) - Number(a.matters)).map((x) => (
                    <div key={x.id} className={styles.row}>
                      <div className={styles.main}>
                        <div className={styles.name}>{saidOf(x)}</div>
                        <div className={styles.sub}>{stopName(x.stop)}{t("sep")}{stateOf(x)}</div>
                        <button className={styles.pairOpen} aria-label={t("patrol.compare.open")} onClick={() => setCmp(x.id)}>
                          <BeforeAfter pair={pairOfSeen(run.id, x, gone)} marked={x.matters} small />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
            {drove && run.stops.length > 0 && (
              <>
                <div className={styles.secHead}><span>{t("patrol.stops")}</span><span>{t("patrol.records.reached", { a: reached, b: run.stops.length })}</span></div>
                <div className={styles.card}>
                  {run.stops.map((s, i) => (
                    <div key={s.id} className={styles.row}>
                      <span className={`${styles.num} ${s.state === "reached" ? styles.ok : s.state === "skipped" ? styles.bad : ""}`}>
                        {s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : i + 1}
                      </span>
                      <div className={styles.main}>
                        <div className={styles.name}>{i + 1} {s.name}</div>
                        {s.note && <div className={styles.sub}>{s.note}</div>}
                        <div className={`${styles.sub} ${s.state === "skipped" ? styles.bad : ""}`}>
                          {s.state === "skipped" ? note(s.reason) : s.at ? t("patrol.records.at", { time: hhmmss(s.at) }) : ""}
                        </div>
                        <Verdicts items={run.annotations.filter((a) => a.target === s.id)} />
                        <Looks items={run.looks.filter((lk) => lk.target === s.id)} runId={run.id} caption={`${i + 1} ${s.name}`} onPhoto={show} />
                        {(s.checks ?? []).map((c) => (
                          <div key={c.id} className={`${styles.sub} ${c.ok === false ? styles.bad : ""}`}>
                            {c.ok === true ? "✓" : c.ok === false ? "✕" : "?"} {c.question}
                            {c.note ? ` — ${c.note}` : ""}
                            {c.answer == null && c.ok == null ? ` (${t("check.noAgent")})` : ""}
                          </div>
                        ))}
                      </div>
                      <div className={styles.thumbs}>
                        {[...s.photos, ...(s.checks ?? []).flatMap((c) => (c.photo ? [c.photo] : []))].map((p) => (
                          <button key={p} className={styles.thumb} onClick={() => show(p, `${i + 1} ${s.name}`)}>
                            <img src={api.patrolPhoto(run.id, p)} alt={`${s.name} ${p}`} loading="lazy" />
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
            {run.findings.length > 0 && (
              <>
                <div className={styles.secHead}><span>{t("patrol.findings")}</span><span>{run.findings.length}</span></div>
                <div className={styles.card}>
                  {run.findings.map((f) => (
                    <div key={f.id} className={`${styles.row} ${at != null && Math.abs(f.at - at) < 1 ? styles.sel : ""}`} onClick={() => setAt(f.at)}>
                      <span className={styles.num} style={{ background: f.normal ? "#636366" : findingColor(f), borderRadius: 6 }}>
                        {kindMark(f.kind)}
                      </span>
                      <div className={styles.main}>
                        <div className={styles.name}>{t(`patrol.kind.${f.kind}`)}{f.size ? `${t("sep")}${t("patrol.size", { m: f.size.toFixed(1) })}` : ""}</div>
                        <div className={styles.sub}>{hhmmss(f.at)}{t("sep")}{t("patrol.leg", { a: place(f.after), b: place(f.before) })}</div>
                        {f.stage === "candidate" && !f.normal && <div className={styles.sub}>{t("patrol.candidate")}</div>}
                        {f.normal && <div className={styles.sub}>{t("patrol.normalDone")}</div>}
                        <Verdicts items={run.annotations.filter((a) => a.target === f.id)} />
                        <Looks items={run.looks.filter((lk) => lk.target === f.id)} runId={run.id} caption={t(`patrol.kind.${f.kind}`)} onPhoto={show} />
                        {f.kind === "obstacle" && !f.normal && (
                          <button className={styles.mini} style={{ marginTop: 6 }} onClick={(e) => { e.stopPropagation(); markNormal(f); }}>{t("patrol.normal")}</button>
                        )}
                      </div>
                      {f.photo && (
                        <button className={styles.thumb} onClick={(e) => { e.stopPropagation(); show(f.photo!, t(`patrol.kind.${f.kind}`)); }}>
                          <img src={api.patrolPhoto(run.id, f.photo)} alt={t(`patrol.kind.${f.kind}`)} loading="lazy" />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
            <div className={styles.foot} style={{ borderTop: "none" }}>
              <span className={styles.hint}>{t("patrol.records.photosLocal")}</span>
            </div>
          </>
        )}
      </div>
      </>}
      {big && (
        <div className={styles.light} onClick={() => setBig(null)} role="dialog">
          <div><img src={big.src} alt={big.caption} /><p>{big.caption}</p></div>
        </div>
      )}
      {large}
    </div>
  );
}
