import { useEffect, useMemo, useRef, useState } from "react";
import type { DriveEvent, DriveList, DriveRecord, NoteCode } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import mapStyles from "../map/map.module.css";
import { useMapCanvas } from "../map/useMapCanvas";
import { arrows, eventTone, frameAt, heldSpans, mss, pathOf, pathView, poseAt, sampleAt } from "./drives";
import styles from "./drives.module.css";

const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);
const hhmmss = (t: number) => new Date(t * 1000).toTimeString().slice(0, 8);
const SPEEDS = [1, 2, 4, 8];
const OWN = new Set(["estop", "estop_release", "take", "drop", "stay", "cancel_retrace"]); // not commands: labels of their own
const gb = (b: number) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);

/** Manual drives, recorded on their own: each by day, and one replayed with its cameras, its path on the map, what
 *  the driver pressed and what the robot was sent, and what anyone did meanwhile. */
export function DrivesModal({ focus, onClose }: { focus: string | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { state, hello, mayRun } = useRobot();
  const [list, setList] = useState<DriveList | null>(null);
  const [selId, setSelId] = useState<string | null>(focus);
  const [rec, setRec] = useState<DriveRecord | null>(null);
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const liveId = state?.drive?.id ?? null;
  const admin = hello?.user.role === "admin";

  const load = () => void api.drives().then((d) => { if (d) setList(d); });
  useEffect(load, [liveId]); // a drive starts or ends: the list changes
  useEffect(() => {
    setRec(null); setPlaying(false);
    if (!selId) return;
    let gone = false; // another drive was chosen before the answer came
    void api.drive(selId).then((r) => { if (r && !gone) { setRec(r); setAt(r.started); } });
    return () => { gone = true; };
  }, [selId]);

  const start = rec?.started ?? 0;
  const end = rec?.ended ?? rec?.samples.at(-1)?.t ?? start;
  // playing: the time moves on with the clock, `speed` times as fast, and stops at the end
  const lastTick = useRef(0);
  useEffect(() => {
    if (!playing) return;
    let id = 0;
    lastTick.current = performance.now();
    const step = (now: number) => {
      const dt = (now - lastTick.current) / 1000;
      lastTick.current = now;
      setAt((a) => {
        const next = a + dt * speed;
        if (next >= end) { setPlaying(false); return end; }
        return next;
      });
      id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [playing, speed, end]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input[type=text], select, textarea")) return;
      if (e.key === "Escape") { if (selId && matchMedia("(max-width: 760px)").matches) setSelId(null); else onClose(); return; }
      if (!rec) return;
      if (e.code === "Space") { e.preventDefault(); setPlaying((p) => (at >= end ? (setAt(start), true) : !p)); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); setAt((a) => Math.max(start, a - (e.shiftKey ? 10 : 1))); }
      else if (e.key === "ArrowRight") { e.preventDefault(); setAt((a) => Math.min(end, a + (e.shiftKey ? 10 : 1))); }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [rec, selId, at, start, end, onClose]);

  const days = useMemo(() => {
    const out: { day: string; drives: DriveList["drives"] }[] = [];
    for (const d of list?.drives ?? []) {
      const day = new Date(d.started * 1000).toLocaleDateString(lang, { month: "long", day: "numeric", weekday: "short" });
      if (out.at(-1)?.day === day) out.at(-1)!.drives.push(d); else out.push({ day, drives: [d] });
    }
    return out;
  }, [list, lang]);

  const keep = (on: boolean) => {
    if (!rec) return;
    void api.keepDrive(rec.id, on).then((r) => {
      if (!r.saved) { toast(t("drive.saveFailed"), true); return; }
      setRec({ ...rec, keep: on });
      load();
    });
  };
  const remove = () => {
    if (!rec || !confirm(t("drive.deleteAsk", { when: `${hhmm(rec.started)}` }))) return;
    void api.deleteDrive(rec.id).then((r) => {
      if (!r.saved) { toast(t("drive.saveFailed"), true); return; }
      setSelId(null);
      load();
    });
  };

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("drive.title")}>
        <header className={styles.head}>
          {selId && <button className={`${styles.back} ${styles.narrowOnly}`} onClick={() => setSelId(null)}>‹ {t("drive.all")}</button>}
          <h2 className={selId ? styles.wideOnly : ""}>{t("drive.title")}</h2>
          {list && <span className={`dim ${styles.usage} ${styles.wideOnly}`}>
            {t("drive.usage", { used: gb(list.used), max: gb(list.max_bytes), days: list.keep_days })}
          </span>}
          <div className={styles.spacer} />
          {rec && mayRun && (
            <button className={`btn ${rec.keep ? "on" : ""}`} aria-pressed={rec.keep} title={t("drive.keep.hint", { days: list?.keep_days ?? 30 })}
              onClick={() => keep(!rec.keep)}>{t(rec.keep ? "drive.kept" : "drive.keep")}</button>
          )}
          {rec && admin && rec.id !== liveId && <button className="btn" onClick={remove}>{t("drive.delete")}</button>}
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={`${styles.body} ${selId ? styles.picked : ""}`}>
          <div className={styles.left}>
            {days.map((g) => (
              <div key={g.day}>
                <div className={styles.group}>{g.day}</div>
                {g.drives.map((d) => (
                  <button key={d.id} className={`${styles.item} ${d.id === selId ? styles.on : ""}`} onClick={() => setSelId(d.id)}>
                    <div className={styles.itemTitle}>
                      {hhmm(d.started)}
                      <small>{d.ended ? mss(d.ended - d.started) : t("drive.recording")}{d.distance ? `${t("sep")}${d.distance.toFixed(0)} m` : ""}</small>
                    </div>
                    <div className={styles.itemSub}>{d.by || t("drive.someone")}</div>
                    <div className={styles.tags}>
                      {d.id === liveId && <span className={`${styles.tag} ${styles.rec}`}>{t("drive.recording")}</span>}
                      {d.estops > 0 && <span className={`${styles.tag} ${styles.stop}`}>{t("drive.estops", { n: d.estops })}</span>}
                      {d.held > 0 && <span className={`${styles.tag} ${styles.held}`}>{t("drive.helds", { n: d.held })}</span>}
                      {d.keep && <span className={styles.tag}>{t("drive.kept")}</span>}
                    </div>
                  </button>
                ))}
              </div>
            ))}
            {list && !list.drives.length && <p className={styles.empty}>{t("drive.none")}</p>}
          </div>
          {rec ? <Replay rec={rec} at={at} setAt={setAt} playing={playing} setPlaying={setPlaying}
            speed={speed} setSpeed={setSpeed} start={start} end={end} live={rec.id === liveId} />
            : <div className={styles.main}><p className={styles.empty}>{list?.drives.length ? t("drive.pick") : ""}</p></div>}
        </div>
      </div>
    </div>
  );
}

interface ReplayProps {
  rec: DriveRecord;
  at: number;
  setAt: (t: number) => void;
  playing: boolean;
  setPlaying: (p: boolean) => void;
  speed: number;
  setSpeed: (s: number) => void;
  start: number;
  end: number;
  live: boolean;
}

function Replay({ rec, at, setAt, playing, setPlaying, speed, setSpeed, start, end, live }: ReplayProps) {
  const { t, note } = useI18n();
  const { map, locations } = useStatic();
  const { state } = useRobot();
  const ms = useMapState();
  const [big, setBig] = useState(rec.cameras[0] ?? "front");
  useEffect(() => setBig(rec.cameras[0] ?? "front"), [rec.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const sample = sampleAt(rec.samples, at);
  const held = useMemo(() => heldSpans(rec.samples), [rec]);
  const path = useMemo(() => pathOf(rec.samples), [rec]);
  const pose = poseAt(rec.samples, at);
  const sameMap = !!map && (rec.map_id == null || rec.map_id === state?.map_id);
  const pct = (t0: number) => `${((t0 - start) / Math.max(0.1, end - start)) * 100}%`;
  const evLabel = (e: DriveEvent) => t((OWN.has(e.kind) ? `drive.ev.${e.kind}` : `cmd.${e.kind}`) as UiKey);
  const why = (code: string | null | undefined) => (code ? note({ code: code as NoteCode, params: {} }) : "");

  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image && sameMap ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, shelves: [], pin: null,
      legs: path.length > 1 ? [{ points: path, kind: "driven" }] : [],
      stops: rec.event_list.filter((e) => e.kind === "estop").flatMap((e) => {
        const p = poseAt(rec.samples, e.t);
        return p ? [{ x: p[0], y: p[1], text: "!", color: "#ff453a" }] : [];
      }),
      locations: locations.filter((l) => l.id === "home"), pose, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    } : null,
  });

  // a drive opens on its path, not the whole map
  const { focus } = mc;
  useEffect(() => {
    const v = map && sameMap ? pathView(path, map.width * map.resolution, map.height * map.resolution) : null;
    if (v) focus(v.center, v.scale);
  }, [rec.id, !!map, sameMap]); // eslint-disable-line react-hooks/exhaustive-deps

  const others = rec.cameras.filter((c) => c !== big);
  const camName = (c: string) => t((c === "back" ? "cam.rear" : c === "front" ? "cam.front" : "drive.camera") as UiKey, { id: c });
  const shot = (c: string) => frameAt(rec.frame_list, c, at);
  const main = shot(big);
  const sent = sample?.sent ?? [0, 0];
  const push = sample?.push ?? [1, 1];
  const scale = sample?.scale ?? 1;

  return (
    <div className={styles.main}>
      <div className={styles.view}>
        <div className={styles.cam}>
          {main ? <img src={api.driveFrame(rec.id, main.photo)} alt={camName(big)} />
            : <span className={styles.hint}>{t(live ? "drive.noFrameLive" : "drive.noFrame")}</span>}
          <span className={styles.camName}>{camName(big)}</span>
          {sample?.estop && <span className={styles.estop}>{t("drive.estopOn")}</span>}
          {others.map((c, i) => {
            const f = shot(c);
            return (
              <button key={c} className={styles.inset} style={{ right: 10 + i * 150 }} title={t("drive.swap")} onClick={() => setBig(c)}>
                {f ? <img src={api.driveFrame(rec.id, f.photo)} alt={camName(c)} /> : <span>{camName(c)}</span>}
              </button>
            );
          })}
        </div>
        <div className={styles.mapBox}>
          {sameMap ? (
            <>
              <canvas ref={mc.canvas} {...mc.handlers} />
              <div className={styles.zoom}>
                <button className={mapStyles.tool} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
                <button className={mapStyles.tool} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
                <button className={mapStyles.tool} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
              </div>
            </>
          ) : <span className={styles.hint}>{t(map ? "drive.otherMap" : "drive.noMap")}</span>}
        </div>
      </div>

      <div className={styles.timeline}>
        <button className={`btn ${styles.play}`} aria-label={t(playing ? "drive.pause" : "drive.play")}
          onClick={() => { if (at >= end) setAt(start); setPlaying(!playing); }}>{playing ? "❚❚" : "▶"}</button>
        <div className={styles.bar}>
          {held.map((h, i) => (
            <span key={i} className={styles.heldSpan} title={why(h.note) || t("drive.held")}
              style={{ left: pct(h.from), width: `max(3px, calc(${pct(h.to)} - ${pct(h.from)}))` }} />
          ))}
          {rec.event_list.map((e, i) => (
            <button key={i} className={`${styles.mark} ${styles[eventTone(e)]}`} style={{ left: pct(e.t) }}
              title={`${mss(e.t - start)} ${evLabel(e)}`} aria-label={evLabel(e)} onClick={() => setAt(e.t)} />
          ))}
          <input type="range" min={start} max={Math.max(end, start + 0.1)} step={0.1} value={at} aria-label={t("drive.time")}
            onChange={(e) => setAt(Number(e.target.value))} />
        </div>
        <span className={`num ${styles.clock}`}>{mss(at - start)} / {mss(end - start)}</span>
        <select className={styles.speed} value={speed} aria-label={t("drive.speed")} onChange={(e) => setSpeed(Number(e.target.value))}>
          {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
        </select>
      </div>

      <div className={styles.lower}>
        <dl className={styles.facts}>
          <div><dt>{t("drive.at")}</dt><dd className="num">{hhmmss(at)}</dd></div>
          <div><dt>{t("drive.keys")}</dt><dd>{arrows(sample?.keys) || "—"}
            {sample?.keys && (push[0] < 1 || push[1] < 1) ? <small> {t("drive.pushed", { v: Math.round(push[0] * 100), w: Math.round(push[1] * 100) })}</small> : null}</dd></div>
          <div><dt>{t("drive.sent")}</dt><dd className="num">{sent[0].toFixed(2)} m/s{t("sep")}{sent[1].toFixed(2)} rad/s</dd></div>
          <div><dt>{t("drive.odom")}</dt><dd className="num">{sample?.odom ? `${sample.odom[0].toFixed(2)} m/s${t("sep")}${sample.odom[1].toFixed(2)} rad/s` : "—"}</dd></div>
          <div><dt>{t("drive.top")}</dt><dd className="num">{sample ? `${sample.top[0].toFixed(2)} m/s${t("sep")}${sample.top[1].toFixed(2)} rad/s` : "—"}</dd></div>
          <div><dt>{t("drive.safety")}</dt>
            <dd className={scale < 1 || sample?.note ? styles.warn : ""}>
              {scale >= 1 && !sample?.note ? t("drive.free")
                : scale <= 0 || scale >= 1 ? t("drive.stopped", { why: why(sample?.note) || t("drive.held") })
                  : t("drive.slowed", { n: Math.round(scale * 100), why: why(sample?.note) })}
            </dd></div>
        </dl>
        <div className={styles.events}>
          <div className={styles.secHead}>{t("drive.events", { n: rec.event_list.length })}</div>
          {rec.event_list.length ? rec.event_list.map((e, i) => (
            <button key={i} className={`${styles.event} ${Math.abs(e.t - at) < 0.5 ? styles.on : ""}`} onClick={() => setAt(e.t)}>
              <span className="num dim">{mss(e.t - start)}</span>
              <span className={`${styles.dot} ${styles[eventTone(e)]}`} />
              <b>{evLabel(e)}</b>
              <span className="dim">{e.by || (e.driver ? t("drive.driver") : t("drive.otherPage"))}</span>
              {!e.ok && <span className={styles.warn}>{why(e.note) || t("drive.failed")}</span>}
            </button>
          )) : <p className={styles.hint}>{t("drive.noEvents")}</p>}
        </div>
      </div>
    </div>
  );
}

