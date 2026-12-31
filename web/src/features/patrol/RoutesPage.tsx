import { NumberInput } from "../../ui/NumberInput";
import { useEffect, useRef, useState } from "react";
import { api } from "../../api/rest";
import type { MapAlignment, MapMoving, NoteCode, PatrolCheck, PatrolRoute, PatrolStop, RoutePlan, Vec2 } from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useCaps, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import { HEADING_PX, type PaintLeg, type PaintStop } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import mapStyles from "../map/map.module.css";
import { dirKey, nextRun, routeStatus, shortWhen } from "./logic";
import { newId, usePatrol } from "./patrolState";
import styles from "./patrol.module.css";
import { Hint } from "../../ui/Hint";

const SAVE_MS = 500;
const HIT_PX = 14;
const SECONDS_PER_STOP = 20; // turning, settling and the final approach, on top of driving and dwelling

/** Patrol routes: the list, a map to place stops on, the stop list, on-the-way options and the schedule. */
export function RoutesPage({ onStarted }: { onStarted: () => void }) {
  const { t, note } = useI18n();
  const toast = useToast();
  const link = useLink();
  const { state, canAct } = useRobot();
  const caps = useCaps();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const pd = usePatrol();
  const [selId, setSelId] = useState<string | null>(null);
  const [draft, setDraft] = useState<PatrolRoute | null>(null);
  const [selStop, setSelStop] = useState<string | null>(null);
  const [aim, setAim] = useState<string | null>(null); // a check of the selected stop that the next map click faces
  useEffect(() => setAim(null), [selStop]);
  const [legs, setLegs] = useState<(RoutePlan | null)[]>([]);
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState<number | null>(null);
  const [newTime, setNewTime] = useState("22:00");
  const [newSkip, setNewSkip] = useState("");
  const saveTimer = useRef<number>();
  const edits = useRef(0);
  const saved = useRef(0);
  const unsent = useRef<PatrolRoute | null>(null); // the edit that waits for the next one
  const grab = useRef<{ kind: "move" | "turn"; i: number } | null>(null);

  const routes = pd.routes.filter((r) => !map || r.map_id === map.map_id);
  // a map made again on the robot: routes and zones left on the old one, lined up and brought over once checked
  const [moving, setMoving] = useState<MapMoving | null>(null);
  const [aligned, setAligned] = useState<MapAlignment | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setAligned(null);
    void api.mapsMoving().then((m) => setMoving(m?.from_map ? m : null));
  }, [map?.map_id]);
  const align = async () => {
    if (!moving?.from_map) return;
    setBusy(true);
    const a = await api.alignMaps(moving.from_map);
    setBusy(false);
    if (a) setAligned(a); else toast(t("patrol.move.alignFailed"), true);
  };
  const moveOver = async () => {
    if (!aligned) return;
    setBusy(true);
    const r = await api.moveMaps({ from_map: aligned.from_map, x: aligned.x, y: aligned.y, theta: aligned.theta });
    setBusy(false);
    if (!r) { toast(t("patrol.move.failed"), true); return; }
    toast(t("patrol.move.done", { routes: r.routes, zones: r.zones }));
    setAligned(null);
    setMoving(null);
    pd.reload();
  };
  const hasBack = !!caps?.cameras.some((c) => c.id === "back");
  useEffect(() => {
    if ((!selId || !routes.some((r) => r.id === selId)) && routes.length) setSelId(routes[0]!.id);
  }, [routes, selId]);
  const server = routes.find((r) => r.id === selId) ?? null;
  useEffect(() => {
    if (edits.current === saved.current) setDraft(server); // the server's copy, unless an edit is on its way
  }, [server]);

  const save = (next: PatrolRoute) => {
    window.clearTimeout(saveTimer.current);
    const n = edits.current;
    unsent.current = next;
    saveTimer.current = window.setTimeout(() => void send(next, n), SAVE_MS);
  };
  /** One edit sent. Refused, it stays on the screen and counts as not saved: the next edit, or a start, sends it again. */
  const send = async (next: PatrolRoute, n: number) => {
    window.clearTimeout(saveTimer.current);
    if (unsent.current === next) unsent.current = null;
    const r = await pd.save(next);
    if (!r) toast(t("toast.zoneSaveFailed"), true);
    else if (edits.current === n) saved.current = n;
    return !!r;
  };
  /** What is on the screen is on the server too. */
  const settled = async () => !draft || edits.current === saved.current || send(draft, edits.current);
  const flush = useRef(() => {});
  flush.current = () => { if (unsent.current) void send(unsent.current, edits.current); };
  useEffect(() => () => flush.current(), []); // leaving the page sends what still waited
  const choose = (id: string) => { // the edits of the one left behind are sent, and no longer hold back what is shown
    if (id !== selId) { flush.current(); edits.current += 1; saved.current = edits.current; }
    setSelId(id);
    setSelStop(null);
  };
  const edit = (fn: (r: PatrolRoute) => PatrolRoute) => {
    if (!draft) return;
    const next = fn(draft);
    edits.current += 1;
    setDraft(next);
    save(next);
  };
  const setStops = (fn: (s: PatrolStop[]) => PatrolStop[]) => edit((r) => ({ ...r, stops: fn(r.stops) }));
  const patchStop = (i: number, patch: Partial<PatrolStop>) => setStops((ss) => ss.map((s, k) => (k === i ? { ...s, ...patch } : s)));

  const home = locations.find((l) => l.id === "home") ?? null;
  const stops = draft?.stops ?? [];

  // Routes between the stops, from the dock and back: the server plans them exactly as it will drive them.
  const geomKey = JSON.stringify([stops.map((s) => [s.x, s.y, !!s.place]), ms.zones, home && [home.x, home.y], map?.map_id]);
  useEffect(() => {
    if (!draft || !map) { setLegs([]); return; }
    let gone = false;
    const seq: { x: number; y: number; reach: boolean }[] = [
      ...(home ? [{ x: home.x, y: home.y, reach: true }] : []),
      ...stops.map((s) => ({ x: s.x, y: s.y, reach: !!s.place })),
      ...(home && stops.length ? [{ x: home.x, y: home.y, reach: true }] : []),
    ];
    const id = window.setTimeout(async () => {
      const out: (RoutePlan | null)[] = [];
      for (let i = 1; i < seq.length; i++) {
        const a = seq[i - 1]!, b = seq[i]!;
        out.push(await api.route({ x: b.x, y: b.y, reach: b.reach, start: [a.x, a.y] }));
      }
      if (!gone) setLegs(out);
    }, 250);
    return () => { gone = true; window.clearTimeout(id); };
  }, [geomKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const legInto = (i: number) => (home ? legs[i] : i > 0 ? legs[i - 1] : undefined); // the leg that ends at stop i
  const unreachable = (i: number) => legInto(i) === null;
  const total = legs.reduce((m, l) => m + (l?.length ?? 0), 0);
  const minutes = Math.max(1, Math.round(
    (total / (caps?.nav_speed || 0.3) + stops.reduce((s, x) => s + x.dwell + SECONDS_PER_STOP, 0)) / 60));

  const paintStops: PaintStop[] = stops.map((s, i) => ({
    x: s.x, y: s.y, text: String(i + 1), color: unreachable(i) ? "#ff453a" : "#3aa0d8",
    yaw: s.place ? null : s.yaw, selected: s.id === selStop, label: s.name,
    aims: s.id === selStop ? s.checks.flatMap((c) => (c.yaw == null ? [] : [c.yaw])) : [],
  }));
  const paintLegs: PaintLeg[] = legs.flatMap((l, i) =>
    l ? [{ points: l.points, kind: home && stops.length && i === legs.length - 1 ? "home" as const : "route" as const }] : []);

  const facing = (from: Vec2 | null, to: Vec2) => (from ? Math.atan2(to[1] - from[1], to[0] - from[0]) : Math.PI / 2);
  const addPoint = (p: Vec2) => {
    const last = stops[stops.length - 1];
    const prev: Vec2 | null = last ? [last.x, last.y] : home ? [home.x, home.y] : null;
    const s: PatrolStop = {
      id: newId("s"), name: t("patrol.stopName", { n: stops.length + 1 }), place: null, x: p[0], y: p[1],
      yaw: facing(prev, p), cameras: ["front"], dwell: 2, note: "", checks: [],
    };
    setStops((ss) => [...ss, s]);
    setSelStop(s.id);
  };
  const addPlace = (id: string) => {
    const l = locations.find((x) => x.id === id);
    if (!l) return;
    const s: PatrolStop = { id: newId("s"), name: l.name, place: l.id, x: l.x, y: l.y, yaw: null, cameras: ["front"], dwell: 2, note: "", checks: [] };
    setStops((ss) => [...ss, s]);
    setSelStop(s.id);
  };
  const reorder = (from: number, to: number) => setStops((ss) => {
    const out = [...ss];
    const [s] = out.splice(from, 1);
    out.splice(to, 0, s!);
    return out;
  });

  const nearStop = (px: Vec2, toCanvas: (x: number, y: number) => Vec2): number => {
    const dpr = devicePixelRatio || 1;
    let best = -1, bestD = HIT_PX * dpr;
    stops.forEach((s, i) => {
      const [x, y] = toCanvas(s.x, s.y), d = Math.hypot(px[0] - x, px[1] - y);
      if (d < bestD) { best = i; bestD = d; }
    });
    return best;
  };

  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, legs: paintLegs, stops: paintStops,
      overlay: aligned?.walls,
      looks: draft?.options.trail ? (draft.look?.points ?? []).map((p) => ({ ...p, back: hasBack })) : [],
      locations: locations.filter((l) => !stops.some((s) => s.place === l.id)), // a stop already names its place
      twin: state?.dry_run ? { pose: state.dry_run.pose, trail: state.dry_run.trail } : null,
      placesLeft: (state?.places_left ?? []).map((p) => ({ at: p.at, to: p.to, label: t("map.placeLeft", { name: p.id === "home" ? t("label.charger") : p.name }) })),
      shelves: [], pin: null, labels: true, dpr, font: getComputedStyle(document.body).fontFamily,
      pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, homeLabel: t("label.charger"),
    } : null,
    onGrab: (_p, view, px) => {
      const dpr = devicePixelRatio || 1;
      const sel = stops.findIndex((s) => s.id === selStop);
      const s = stops[sel];
      if (s && !s.place && s.yaw != null) { // the heading arrow's tip
        const [cx, cy] = view.toCanvas(s.x, s.y), [ax, ay] = view.toCanvas(s.x + Math.cos(s.yaw), s.y + Math.sin(s.yaw));
        const a = Math.atan2(ay - cy, ax - cx), tip: Vec2 = [cx + Math.cos(a) * HEADING_PX * dpr, cy + Math.sin(a) * HEADING_PX * dpr];
        if (Math.hypot(px[0] - tip[0], px[1] - tip[1]) < HIT_PX * dpr) { grab.current = { kind: "turn", i: sel }; return true; }
      }
      const i = nearStop(px, view.toCanvas);
      if (i >= 0 && !stops[i]!.place) { grab.current = { kind: "move", i }; setSelStop(stops[i]!.id); return true; }
      return false;
    },
    onGrabMove: (p) => {
      const g = grab.current;
      if (!g || !draft) return;
      const s = stops[g.i]!;
      const patch = g.kind === "turn" ? { yaw: Math.atan2(p[1] - s.y, p[0] - s.x) } : { x: p[0], y: p[1] };
      setDraft({ ...draft, stops: stops.map((x, k) => (k === g.i ? { ...x, ...patch } : x)) }); // saved on release
    },
    onGrabEnd: (_p, moved) => {
      grab.current = null;
      if (draft && moved) { edits.current += 1; save(draft); }
    },
    onClick: (p) => {
      if (!draft) return;
      const at = stops.findIndex((s) => s.id === selStop);
      if (aim && at >= 0) { // a check faces where someone clicked: the door it is to photograph
        const s = stops[at]!;
        const yaw = Math.atan2(p[1] - s.y, p[0] - s.x);
        patchStop(at, { checks: s.checks.map((c) => (c.id === aim ? { ...c, yaw } : c)) });
        setAim(null);
        return;
      }
      const v = mc.view.current;
      if (v) {
        const i = nearStop(v.toCanvas(p[0], p[1]), v.toCanvas);
        if (i >= 0) { setSelStop(stops[i]!.id); return; }
      }
      addPoint(p);
    },
  });

  const newRoute = () => {
    if (!map) return;
    const r: PatrolRoute = {
      id: newId("r"), name: t("patrol.defaultName", { n: routes.length + 1 }), map_id: map.map_id, stops: [],
      options: { trail: true, people: true, obstacles: true, light: true },
      schedule: { enabled: false, times: [], days: [0, 1, 2, 3, 4], skip: [] }, trial: null, validated: false, look: null,
    };
    void pd.save(r).then((s) => { if (s) choose(s.id); else toast(t("toast.zoneSaveFailed"), true); });
  };
  const removeRoute = () => {
    if (!draft || !confirm(t("patrol.deleteConfirm", { name: draft.name }))) return;
    window.clearTimeout(saveTimer.current);
    unsent.current = null; // or it would come back with the edit still waiting
    void pd.remove(draft.id).then((ok) => {
      if (!ok) { toast(t("toast.zoneSaveFailed"), true); return; }
      saved.current = edits.current;
      setSelId(null);
      setDraft(null);
    });
  };

  const live = state?.patrol ?? null;
  const start = async () => {
    if (!draft || !await settled()) return; // what is on screen first
    if (link.act({ t: "patrol_start", route: draft.id })) onStarted();
    else toast(t("toast.someoneElse"), true);
  };
  const [canDry, setCanDry] = useState(false);
  useEffect(() => { void api.twinSync().then((s) => setCanDry(!!s?.configured)); }, []);
  const tryFirst = async () => { // the route on the twin first (dry_run.py): saved as on screen, then sent
    if (!draft || !await settled()) return;
    const r = await api.dryRun({ kind: "patrol", route: draft.id, x: null, y: null, yaw: null, place: null, name: draft.name });
    if (typeof r === "string") toast(t("dry.cannot", { why: note({ code: r as NoteCode, params: {} }) || r }), true);
    else { toast(t("dry.started", { name: draft.name })); onStarted(); }
  };

  const cameras = caps?.cameras ?? [];
  const placeChoices = locations.filter((l) => l.id !== "home" && !l.id.endsWith("_home"));
  const sch = draft?.schedule;

  return (
    <div className={styles.body}>
      <div className={styles.left}>
        {routes.map((saved) => {
          const r = draft?.id === saved.id ? draft : saved; // the one being edited as it is now, before it is saved
          const st = routeStatus(r);
          const next = nextRun(r);
          return (
            <button key={r.id} className={`${styles.item} ${r.id === selId ? styles.on : ""}`} onClick={() => choose(r.id)}>
              <div className={styles.itemTitle}>{r.name}</div>
              <div className={styles.itemSub}>
                {t("patrol.stopsCount", { n: r.stops.length })}{r.schedule.enabled && r.schedule.times.length ? `${t("sep")}${r.schedule.times.join("、")}` : ""}
              </div>
              <span className={`${styles.chip} ${styles[st.tone]}`}>
                {t(st.key)}{next ? `${t("sep")}${t("patrol.next", { when: shortWhen(next) })}` : ""}
              </span>
            </button>
          );
        })}
        {!routes.length && <p className={styles.empty}>{t("patrol.noRoutes")}</p>}
        <button className={styles.add} onClick={newRoute}>{t("patrol.newRoute")}</button>
      </div>

      <div className={styles.center}>
        <div className={styles.mapBox}>
          <canvas ref={mc.canvas} style={{ cursor: draft ? "crosshair" : "default" }} {...mc.handlers} />
          {!moving && <div className={styles.float} style={{ left: 10, top: 10 }}>{t(aim ? "check.aim.hint" : "patrol.tip")}</div>}
          {moving && (
            <div className={styles.moveBar} role="status">
              <div className={styles.main}>
                <b>{t("patrol.move.title")}</b>
                <div className={styles.sub}>
                  {aligned
                    ? t("patrol.move.check", { pct: Math.round(aligned.share * 100) })
                    : t("patrol.move.what", { routes: moving.routes.length, names: moving.routes.join(t("map.zone.sep")) || "-",
                      zones: moving.zones })}
                </div>
              </div>
              {aligned ? (
                <>
                  <button className="btn" disabled={busy} onClick={() => setAligned(null)}>{t("patrol.move.cancel")}</button>
                  <button className="btn primary" disabled={busy} onClick={moveOver}>{t("patrol.move.go")}</button>
                </>
              ) : <button className="btn primary" disabled={busy} onClick={align}>{busy ? "…" : t("patrol.move.align")}</button>}
            </div>
          )}
          <div className={`${styles.float} ${styles.legend}`} style={{ left: 10, bottom: 10 }}>
            <span><i style={{ background: "#3aa0d8" }} />{t("patrol.legend.route")}</span>
            <span><i style={{ background: "repeating-linear-gradient(90deg,#8e8e93 0 6px,transparent 6px 10px)" }} />{t("patrol.legend.home")}</span>
          </div>
          <div className={styles.zoom}>
            <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
            <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
            <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
          </div>
        </div>
        {draft && (
          <div className={styles.toggles}>
            <h4>{t("patrol.onTheWay")}</h4>
            {(["trail", "obstacles", "people", "light"] as const).map((k) => (
              <div key={k} className={styles.row}>
                <div className={styles.main}>
                  <div className={styles.name}>{t(`patrol.opt.${k}`)}</div>
                  <div className={styles.sub}>{t(`patrol.opt.${k}.hint`)}</div>
                  {k === "trail" && draft.options.trail && (
                    <div className={styles.sub} style={{ marginTop: 6 }}>
                      {draft.look
                        ? t("patrol.look.plan", { n: draft.look.points.length, a: Math.round(draft.look.before * 100),
                          b: Math.round(draft.look.expected * 100) })
                        : t("patrol.look.none")}
                      {draft.look && (
                        <button className={styles.mini} style={{ marginTop: 6, display: "block" }} onClick={() => {
                          void api.replanLooks(draft.id).then((r) => {
                            toast(t(r ? "patrol.look.replanned" : "patrol.look.replanFailed"), !r);
                            if (r) pd.reload();
                          });
                        }}>{t("patrol.look.replan")}</button>
                      )}
                    </div>
                  )}
                  {k === "obstacles" && draft.options.obstacles && (
                    <button className={styles.mini} style={{ marginTop: 6 }} onClick={() => {
                      void api.resetBaseline(draft.id).then((ok) => toast(t(ok ? "patrol.resetBaseline.done" : "toast.zoneSaveFailed"), !ok));
                    }}>{t("patrol.resetBaseline")}</button>
                  )}
                </div>
                <button className={`${styles.switch} ${draft.options[k] ? styles.on : ""}`} role="switch" aria-checked={draft.options[k]}
                  aria-label={t(`patrol.opt.${k}`)} onClick={() => edit((r) => ({ ...r, options: { ...r.options, [k]: !r.options[k] } }))} />
              </div>
            ))}
          </div>
        )}
      </div>

      <div className={styles.right}>
        {!draft ? (routes.length ? <p className={styles.empty}>{t("patrol.pickRoute")}</p> : (
          <div className={styles.firstSteps}>
            <h3>{t("patrol.first.title")}</h3>
            <ol>{(["1", "2", "3", "4"] as const).map((n) => <li key={n}>{t(`patrol.first.${n}`)}</li>)}</ol>
          </div>
        )) : (
          <>
            <div className="row">
              <input className={`field ${styles.nameField}`} value={draft.name} aria-label={t("patrol.name")} maxLength={100}
                onChange={(e) => edit((r) => ({ ...r, name: e.target.value || r.name }))} />
              <button className={styles.icon} title={t("patrol.delete")} aria-label={t("patrol.delete")} onClick={removeRoute}>🗑</button>
            </div>

            <div className={styles.secHead}><span>{t("patrol.stops")}</span><span>{t("patrol.stopsCount", { n: stops.length })}</span></div>
            <div className={styles.card}>
              {stops.map((s, i) => (
                <div key={s.id} draggable
                  className={`${styles.row} ${s.id === selStop ? styles.sel : ""} ${dragOver === i && dragFrom !== i ? styles.dragOver : ""}`}
                  onClick={() => setSelStop(s.id)}
                  onDragStart={() => setDragFrom(i)}
                  onDragOver={(e) => { e.preventDefault(); setDragOver(i); }}
                  onDragEnd={() => { setDragFrom(null); setDragOver(null); }}
                  onDrop={() => { if (dragFrom != null && dragFrom !== i) reorder(dragFrom, i); setDragFrom(null); setDragOver(null); }}>
                  <span className={styles.grip} aria-hidden>⋮⋮</span>
                  <span className={`${styles.num} ${unreachable(i) ? styles.bad : ""}`}>{i + 1}</span>
                  <div className={styles.main}>
                    <input className={styles.inline} value={s.name} maxLength={100} aria-label={t("patrol.name")}
                      onChange={(e) => patchStop(i, { name: e.target.value || s.name })} />
                    <div className={`${styles.sub} ${unreachable(i) ? styles.bad : ""}`}>
                      {s.place ? t("patrol.kind.place") : t("patrol.kind.point")}
                      {!s.place && `${t("sep")}${s.yaw == null ? t("patrol.facingWay") : t("patrol.facing", { dir: t(dirKey(s.yaw)) })}`}
                      {unreachable(i) && `${t("sep")}${t("patrol.unreachable")}`}
                    </div>
                    <div className={styles.controls}>
                      {cameras.map((c) => {
                        const on = s.cameras.includes(c.id);
                        return (
                          <button key={c.id} className={`${styles.mini} ${on ? styles.on : ""}`} aria-pressed={on}
                            onClick={(e) => {
                              e.stopPropagation();
                              const next = on ? s.cameras.filter((x) => x !== c.id) : [...s.cameras, c.id];
                              if (next.length) patchStop(i, { cameras: next });
                            }}>
                            {t(c.role === "back" ? "patrol.cam.back" : "patrol.cam.front")}
                          </button>
                        );
                      })}
                      <label onClick={(e) => e.stopPropagation()}>
                        {t("patrol.dwell.before")}{" "}
                        <NumberInput className={styles.seconds} lo={0} hi={120} step={0.5} value={s.dwell} label={t("patrol.dwell", { s: s.dwell })}
                          onSave={(v) => patchStop(i, { dwell: v })} />
                        {" "}{t("patrol.dwell.after")}
                      </label>
                    </div>
                    {s.id === selStop && (
                      <input className={`field ${styles.noteField}`} value={s.note} maxLength={500} placeholder={t("patrol.note")}
                        aria-label={t("patrol.note")} onChange={(e) => patchStop(i, { note: e.target.value })} />
                    )}
                    {s.id === selStop && (
                      <StopChecks checks={s.checks} onChange={(checks) => patchStop(i, { checks })} aiming={aim}
                        onAim={(id) => setAim(aim === id ? null : id)} />
                    )}
                    {s.id !== selStop && s.checks.length > 0 && (
                      <div className={styles.sub}>{t("check.count", { n: s.checks.length })}</div>
                    )}
                  </div>
                  <button className={styles.icon} title={t("patrol.remove")} aria-label={t("patrol.remove")}
                    onClick={(e) => { e.stopPropagation(); setStops((ss) => ss.filter((_, k) => k !== i)); }}>✕</button>
                </div>
              ))}
              {home && (
                <div className={styles.row}>
                  <span className={`${styles.num} ${styles.home}`}>⌂</span>
                  <div className={styles.main}>
                    <div className={styles.name} style={{ color: "var(--ink-2)" }}>{t("patrol.home")}</div>
                    <div className={styles.sub}>{t("patrol.homeHint")}</div>
                  </div>
                </div>
              )}
            </div>
            {placeChoices.length > 0 && (
              <div>
                <select className="field" value="" onChange={(e) => addPlace(e.target.value)} aria-label={t("patrol.addPlace")}>
                  <option value="">{t("patrol.addPlace")}</option>
                  {placeChoices.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                </select>
                <p className={styles.hint} style={{ marginTop: 6 }}>{t("patrol.placeSync")}</p>
              </div>
            )}

            {sch && (
              <>
                <div className={styles.secHead}><span>{t("patrol.schedule")}</span></div>
                <div className={styles.card}>
                  <div className={styles.row}>
                    <div className={styles.main}>
                      <div className={styles.name}>{t("patrol.schedule.on")}</div>
                      {!draft.validated && <div className={styles.warnText}>⚠︎ {t("patrol.schedule.needTrial")}</div>}
                    </div>
                    <button className={`${styles.switch} ${sch.enabled ? styles.on : ""}`} role="switch" aria-checked={sch.enabled}
                      aria-label={t("patrol.schedule.on")} disabled={!draft.validated}
                      onClick={() => edit((r) => ({ ...r, schedule: { ...r.schedule, enabled: !r.schedule.enabled } }))} />
                  </div>
                  <div className={`${styles.row} ${styles.wrap}`}>
                    {sch.times.map((tm) => (
                      <span key={tm} className={styles.tag}>{tm}
                        <button aria-label="✕" onClick={() => edit((r) => ({ ...r, schedule: { ...r.schedule, times: r.schedule.times.filter((x) => x !== tm) } }))}>✕</button>
                      </span>
                    ))}
                    <input type="time" className={styles.picker} value={newTime} onChange={(e) => setNewTime(e.target.value)} />
                    <button className={styles.mini} onClick={() => {
                      if (/^\d\d:\d\d$/.test(newTime) && !sch.times.includes(newTime))
                        edit((r) => ({ ...r, schedule: { ...r.schedule, times: [...r.schedule.times, newTime].sort() } }));
                    }}>{t("patrol.schedule.addTime")}</button>
                  </div>
                  <div className={styles.row}>
                    <div className={styles.days}>
                      {[0, 1, 2, 3, 4, 5, 6].map((d) => {
                        const on = sch.days.includes(d);
                        return (
                          <button key={d} className={`${styles.day} ${on ? styles.on : ""}`} aria-pressed={on}
                            onClick={() => edit((r) => ({ ...r, schedule: { ...r.schedule, days: on ? r.schedule.days.filter((x) => x !== d) : [...r.schedule.days, d].sort() } }))}>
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
                        <button aria-label="✕" onClick={() => edit((r) => ({ ...r, schedule: { ...r.schedule, skip: r.schedule.skip.filter((x) => x !== d) } }))}>✕</button>
                      </span>
                    ))}
                    <input type="date" className={styles.picker} value={newSkip} onChange={(e) => setNewSkip(e.target.value)} />
                    <button className={styles.mini} onClick={() => {
                      if (/^\d{4}-\d\d-\d\d$/.test(newSkip) && !sch.skip.includes(newSkip))
                        edit((r) => ({ ...r, schedule: { ...r.schedule, skip: [...r.schedule.skip, newSkip].sort() } }));
                    }}>＋</button>
                  </div>
                  <div className={styles.row}><Hint className={styles.hint} more={t("patrol.schedule.rules.more")}>{t("patrol.schedule.rules")}</Hint></div>
                </div>
              </>
            )}

            <div className={styles.foot}>
              <span className={styles.hint}>{stops.length ? t("patrol.total", { m: total.toFixed(0), min: minutes }) : ""}</span>
              {canDry && (
                <button className="btn" disabled={!stops.length || !!state?.dry_run && state.dry_run.ended == null}
                  title={t("dry.toggle.hint")} onClick={() => void tryFirst()}>{t("dry.patrol")}</button>
              )}
              <button className="btn primary" disabled={!canAct || !!live || !stops.length || stops.some((_, i) => unreachable(i))}
                onClick={() => void start()}>
                {live?.route === draft.id ? t("patrol.running") : draft.validated ? t("patrol.runNow") : t("patrol.trialRun")}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

const CHECK_KINDS = ["door_closed", "window_closed", "lights_off", "nobody", "custom"] as const;
type CheckKind = (typeof CHECK_KINDS)[number];

/** A stop's checks: what to look at (door, window, lights, nobody, or anything), asked of an agent with a photo. */
function StopChecks({ checks, onChange, aiming, onAim }: {
  checks: PatrolCheck[]; onChange: (c: PatrolCheck[]) => void; aiming: string | null; onAim: (id: string) => void;
}) {
  const { t } = useI18n();
  const add = (kind: CheckKind) => onChange([...checks, {
    id: `c${Date.now().toString(36)}`, kind, question: kind === "custom" ? "" : t(`check.q.${kind}`), yaw: null,
    light: kind !== "lights_off", expect: kind === "nobody" ? "no" : "yes",
  }]);
  const patch = (k: number, p: Partial<PatrolCheck>) => onChange(checks.map((c, j) => (j === k ? { ...c, ...p } : c)));
  return (
    <div className={styles.checks} onClick={(e) => e.stopPropagation()}>
      <div className={styles.sub}>{t("check.title")}</div>
      {checks.map((c, k) => (
        <div key={c.id} className={styles.checkRow}>
          <span className={styles.tag}>{t(`check.kind.${c.kind}`)}</span>
          <input className="field" style={{ flex: 1, minWidth: 0 }} value={c.question} maxLength={300}
            placeholder={t("check.q.custom")} aria-label={t("check.question")}
            onChange={(e) => patch(k, { question: e.target.value })} />
          <select className={styles.picker} value={c.expect} aria-label={t("check.expect")} title={t("check.expect")}
            onChange={(e) => patch(k, { expect: e.target.value as "yes" | "no" })}>
            <option value="yes">{t("check.expect.yes")}</option>
            <option value="no">{t("check.expect.no")}</option>
          </select>
          <label className={styles.sub} title={t("check.yaw.hint")}>
            {t("check.yaw")}{" "}
            <NumberInput className={styles.seconds} lo={-180} hi={180} step={1} label={t("check.yaw")} placeholder="—"
              value={c.yaw == null ? null : Math.round((c.yaw * 180) / Math.PI)} onEmpty={() => patch(k, { yaw: null })}
              onSave={(v) => patch(k, { yaw: (v * Math.PI) / 180 })} />°
          </label>
          <button className={`btn ${aiming === c.id ? "primary" : ""}`} style={{ height: 28, fontSize: 14.5 }}
            title={t("check.aim.hint")} onClick={() => onAim(c.id)}>{t(aiming === c.id ? "check.aim.now" : "check.aim")}</button>
          <label className={styles.sub} title={t("check.light.hint")}>
            <input type="checkbox" checked={c.light} onChange={(e) => patch(k, { light: e.target.checked })} /> {t("check.light")}
          </label>
          <button className={styles.icon} aria-label={t("patrol.remove")} onClick={() => onChange(checks.filter((_, j) => j !== k))}>✕</button>
        </div>
      ))}
      <div className={`row ${styles.wrap}`}>
        {CHECK_KINDS.map((k) => (
          <button key={k} className="btn" style={{ height: 28, fontSize: 14.5 }} disabled={checks.length >= 12}
            onClick={() => add(k)}>+ {t(`check.kind.${k}`)}</button>
        ))}
      </div>
    </div>
  );
}
