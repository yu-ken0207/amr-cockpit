import { useCallback, useEffect, useState } from "react";
import type { FleetAlign, FleetGoal, FleetState, FleetTask, FleetTaskNew, MapInfo, SessionInfo } from "../../api/protocol";
import { api } from "../../api/rest";
import { LANGS, useI18n, type Lang, type UiKey } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { whyText } from "../assistant/steps";
import { SignIn } from "../auth/SignIn";
import status from "../status/status.module.css";
import { FleetMap } from "./FleetMap";
import { RobotCard } from "./RobotCard";
import { alignToRef, apply, invert, mul } from "./geom";
import styles from "./fleet.module.css";

type FleetThen = FleetTaskNew["then"];

const POLL_MS = 1000;
const THENS: FleetThen[] = ["stay", "photo", "home"];

/** `state` with robot `rid` where it would stand with its map moved to `align`, while that is being set. */
function moved(state: FleetState, rid: string, align: FleetAlign): FleetState {
  const was = state.align[rid] ?? { x: 0, y: 0, theta: 0 };
  const m = mul(alignToRef(align), invert(alignToRef(was)));
  return {
    ...state,
    robots: state.robots.map((r) => {
      if (r.id !== rid || !r.pose) return r;
      const [x, y] = apply(m, r.pose[0], r.pose[1]);
      return { ...r, pose: [x, y, r.pose[2] + align.theta - was.theta] };
    }),
  };
}

/** The page of several robots (fleet.py): all on one map, a card with each one's camera, tasks for the nearest idle one, the queue, and setting
 *  each robot's map onto the reference one. Each robot's own page is a link away. */
export function FleetPage() {
  const { t, note, lang, setLang } = useI18n();
  const toast = useToast();
  const [session, setSession] = useState<SessionInfo | null | undefined>(undefined);
  const [state, setState] = useState<FleetState | null>(null);
  const [maps, setMaps] = useState<Record<string, MapInfo | null>>({});
  const [goal, setGoal] = useState<FleetGoal | null>(null);
  const [robot, setRobot] = useState("");
  const [then, setThen] = useState<FleetThen>("stay");
  const [aligning, setAligning] = useState<{ robot: string; align: FleetAlign } | null>(null);

  const load = useCallback(() => void api.session().then(setSession), []);
  useEffect(load, [load]);
  const signedIn = !!session?.user;
  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    const tick = async () => {
      const s = await api.fleet();
      if (!live) return;
      if (s) setState(s);
      else load(); // signed out meanwhile, or the server went away
    };
    void tick();
    const id = setInterval(() => void tick(), POLL_MS);
    return () => { live = false; clearInterval(id); };
  }, [signedIn, load]);

  const mapOf = useCallback((id: string) => {
    if (id in maps) return;
    setMaps((m) => ({ ...m, [id]: null }));
    void api.fleetMap(id).then((map) => setMaps((m) => ({ ...m, [id]: map })));
  }, [maps]);
  useEffect(() => { if (state) mapOf(state.reference); }, [state?.reference, mapOf]);
  useEffect(() => { if (aligning) mapOf(aligning.robot); }, [aligning?.robot, mapOf]);

  if (session === undefined) return null;
  if (!session?.user) return <SignIn onSignedIn={load} />;
  const role = session.user.role;
  const mayRun = role !== "viewer";
  if (!state) return <main className={styles.page} />;

  const name = (id: string | null | undefined) => state.robots.find((r) => r.id === id)?.name ?? id ?? "";
  const send = async () => {
    if (!goal) return;
    const { saved, detail } = await api.addFleetTask({ goal, robot: robot || null, then });
    if (!saved) { toast(detail, true); return; }
    toast(saved.state === "running" ? t("fleet.sent", { name: name(saved.robot) })
      : saved.asked ? t("fleet.queuedFor", { name: name(saved.asked) }) : t("fleet.queued"));
    setGoal(null);
  };
  const online = state.robots.filter((r) => r.online).length;
  const stopAll = async () => {
    const got = await api.fleetEstop();
    if (!got) toast(t("fleet.stopAll.offline"), true);
    else if (got.failed.length) toast(t("fleet.stopAll.failed", { names: got.failed.join(", ") }), true);
    else toast(t("fleet.stopAll.done"));
  };
  const saveAlign = async () => {
    if (!aligning) return;
    const { saved, detail } = await api.setFleetAlign(aligning.robot, aligning.align);
    toast(saved ? t("fleet.align.saved") : detail, !saved);
  };
  const nudge = (k: keyof FleetAlign, by: number) =>
    setAligning((a) => a && { ...a, align: { ...a.align, [k]: Math.round((a.align[k] + by) * 1000) / 1000 } });

  const taskLine = (k: FleetTask) => {
    const where = k.goal.name || t("fleet.point", { x: k.goal.x.toFixed(1), y: k.goal.y.toFixed(1) });
    const who = k.robot ? name(k.robot) : k.asked ? t("fleet.waitsFor", { name: name(k.asked) }) : t("fleet.waitsAny");
    return { where, who };
  };
  const live = state.tasks.filter((k) => k.state === "queued" || k.state === "running");
  const ended = state.tasks.filter((k) => k.state !== "queued" && k.state !== "running").slice(0, 6);
  const others = state.robots.filter((r) => !r.reference);

  return (
    <main className={styles.page}>
      <header className={styles.head}>
        <h1>{t("fleet.title")}</h1>
        <span className="chip glass"><span className={styles.dot} style={{ background: online ? "var(--go)" : "var(--stop)" }} />
          {t("fleet.online", { n: online, all: state.robots.length })}</span>
        <span className={styles.space} />
        <span className="dim">{session.user.name || t(`role.${role}` as UiKey)}</span>
        <select className="field" value={lang} aria-label={t("lang.label")} onChange={(e) => setLang(e.target.value as Lang)}>
          {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
        </select>
        <button className={`chip ${status.estopButton}`} title={t("fleet.stopAll.hint")} onClick={() => void stopAll()}>{t("fleet.stopAll")}</button>
      </header>
      <div className={styles.body}>
        <div className={styles.main}>
          <FleetMap state={aligning ? moved(state, aligning.robot, aligning.align) : state} refMap={maps[state.reference] ?? null} goal={goal}
            onPick={mayRun && !aligning ? (x, y) => setGoal({ x, y, yaw: null, name: "" }) : undefined}
            aligning={aligning && { map: maps[aligning.robot] ?? null, align: aligning.align }} />
          <div className={styles.robots}>{state.robots.map((r) => <RobotCard key={r.id} robot={r} />)}</div>
        </div>
        <aside className={styles.side}>
          {state.warnings.map((w) => (
            <p key={w.robots.join()} className={styles.warn} role="alert">
              {t("fleet.stuck", { a: name(w.robots[0]), b: name(w.robots[1]), m: w.distance })}
            </p>
          ))}

          {mayRun && !aligning && (
            <section className={`glass ${styles.card}`}>
              <h2>{t("fleet.task.title")}</h2>
              <label className={styles.label}>{t("fleet.task.where")}</label>
              <select className="field" value={goal?.name ? goal.name : ""}
                onChange={(e) => {
                  const p = state.places.find((q) => q.name === e.target.value);
                  setGoal(p ? { x: p.x, y: p.y, yaw: p.theta, name: p.name } : null);
                }}>
                <option value="">{goal && !goal.name ? t("fleet.point", { x: goal.x.toFixed(1), y: goal.y.toFixed(1) }) : t("fleet.task.pick")}</option>
                {state.places.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
              </select>
              <label className={styles.label}>{t("fleet.task.robot")}</label>
              <select className="field" value={robot} onChange={(e) => setRobot(e.target.value)}>
                <option value="">{t("fleet.task.nearest")}</option>
                {state.robots.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <label className={styles.label}>{t("fleet.task.then")}</label>
              <div className={styles.thens}>
                {THENS.map((k) => (
                  <button key={k} className={`chip glass ${then === k ? "on" : ""}`} aria-pressed={then === k}
                    onClick={() => setThen(k)}>{t(`fleet.then.${k}`)}</button>
                ))}
              </div>
              <button className="btn primary" disabled={!goal} onClick={() => void send()}>{t("fleet.task.send")}</button>
            </section>
          )}

          <section className={`glass ${styles.card}`}>
            <h2>{t("fleet.tasks")}</h2>
            {!live.length && !ended.length && <p className="dim">{t("fleet.tasks.none")}</p>}
            {[...live, ...ended].map((k) => {
              const { where, who } = taskLine(k);
              const over = k.state !== "queued" && k.state !== "running";
              return (
                <div key={k.id} className={`${styles.task} ${over ? styles.over : ""}`}>
                  <div>
                    <b>{where}</b>
                    <span className="dim">{t(`fleet.task.state.${k.state}`)} · {who}{k.then !== "stay" && ` · ${t(`fleet.then.${k.then}`)}`}</span>
                    {k.state === "failed" && k.why && <span className={styles.why}>{whyText(k.why, t, note)}</span>}
                  </div>
                  {!over && mayRun && <button className="btn" onClick={() => void api.cancelFleetTask(k.id)}>{t("fleet.task.cancel")}</button>}
                </div>
              );
            })}
          </section>

          {role === "admin" && others.length > 0 && (
            <section className={`glass ${styles.card}`}>
              <h2>{t("fleet.align.title")}</h2>
              {!aligning ? (
                <>
                  <p className="dim">{t("fleet.align.hint", { name: name(state.reference) })}</p>
                  <div className={styles.thens}>
                    {others.map((r) => (
                      <button key={r.id} className="chip glass"
                        onClick={() => setAligning({ robot: r.id, align: state.align[r.id] ?? { x: 0, y: 0, theta: 0 } })}>{r.name}</button>
                    ))}
                  </div>
                </>
              ) : (
                <>
                  <p className="dim">{t("fleet.align.moving", { name: name(aligning.robot) })}</p>
                  {(["x", "y"] as const).map((k) => (
                    <div key={k} className={styles.nudge}>
                      <span>{t(`fleet.align.${k}`)}</span>
                      <button className="btn" onClick={() => nudge(k, -0.5)}>−0.5</button>
                      <button className="btn" onClick={() => nudge(k, -0.05)}>−0.05</button>
                      <b className="num">{aligning.align[k].toFixed(2)} m</b>
                      <button className="btn" onClick={() => nudge(k, 0.05)}>+0.05</button>
                      <button className="btn" onClick={() => nudge(k, 0.5)}>+0.5</button>
                    </div>
                  ))}
                  <div className={styles.nudge}>
                    <span>{t("fleet.align.theta")}</span>
                    <button className="btn" onClick={() => nudge("theta", -Math.PI / 36)}>−5°</button>
                    <button className="btn" onClick={() => nudge("theta", -Math.PI / 360)}>−0.5°</button>
                    <b className="num">{(aligning.align.theta * 180 / Math.PI).toFixed(1)}°</b>
                    <button className="btn" onClick={() => nudge("theta", Math.PI / 360)}>+0.5°</button>
                    <button className="btn" onClick={() => nudge("theta", Math.PI / 36)}>+5°</button>
                  </div>
                  <div className={styles.thens}>
                    <button className="btn primary" onClick={() => void saveAlign()}>{t("fleet.align.save")}</button>
                    <button className="btn" onClick={() => setAligning(null)}>{t("fleet.align.done")}</button>
                  </div>
                </>
              )}
            </section>
          )}
        </aside>
      </div>
    </main>
  );
}
