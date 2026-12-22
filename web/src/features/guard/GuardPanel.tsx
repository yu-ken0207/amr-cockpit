import { useRef, useState } from "react";
import type { GuardLive, Pose } from "../../api/protocol";
import { useI18n, type UiKey } from "../../i18n";
import { ThisTime } from "../status/ThisTime";
import { useLink, useRobot, useStatic } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import { useMapState } from "../map/mapState";
import { HEADING_PX } from "../map/paint";
import { useMapCanvas } from "../map/useMapCanvas";
import patrol from "../patrol/patrol.module.css";
import styles from "../follow/follow.module.css";
import own from "./guard.module.css";
import { MARK_COLOR, UNTIL, untilOf, type UntilChoice } from "./guard";

const SPOT_COLOR = "#bf5af2";
const GRAB_PX = 16; // the heading arrow's tip is grabbed within this (CSS pixels)

/** 24-hour time, with the date when it is not today. */
const hhmm = (t: number) => {
  const d = new Date(t * 1000);
  const hm = d.toTimeString().slice(0, 5);
  return d.toDateString() === new Date().toDateString() ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
};

/** The guard's spot and what it saw, for a map (the full map, the mini map, the records). */
export function guardLayers(g: { spot: Pose | null; marks: { x: number; y: number; verdict: keyof typeof MARK_COLOR }[] } | null) {
  if (!g) return { stops: [], marks: [] };
  return {
    stops: g.spot ? [{ x: g.spot[0], y: g.spot[1], yaw: g.spot[2], text: "", color: SPOT_COLOR }] : [],
    marks: g.marks.map((m) => ({ at: [m.x, m.y] as [number, number], color: MARK_COLOR[m.verdict] })),
  };
}

function useLine() {
  const { t } = useI18n();
  const { state } = useRobot();
  return (g: GuardLive) => [
    t(g.where === "dock" ? "guard.at.dock" : "guard.at.spot"),
    t("guard.told", { n: g.told }),
    g.until ? t("guard.untilAt", { at: hhmm(g.until) }) : t("guard.untilStop"),
    state?.status?.battery != null ? t("guard.battery", { n: state.status.battery }) : "",
  ].filter(Boolean).join(" · ");
}

/** The guard (guard.py): where to stand guard and until when, or how it is doing and a way to stop it. */
export function GuardPanel() {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const line = useLine();
  const { state, canAct } = useRobot();
  const { map, locations } = useStatic();
  const ms = useMapState();
  const g = state?.guard ?? null;
  const [where, setWhere] = useState<"dock" | "spot">("dock");
  const [spot, setSpot] = useState<Pose | null>(null);
  const [until, setUntil] = useState<UntilChoice>("morning");
  const turning = useRef(false);
  const shown = g?.spot ?? spot;
  const mc = useMapCanvas({
    map,
    layers: (dpr) => map && ms.image ? {
      map, image: ms.image, zones: ms.zones, trail: [], route: null, shelves: [], pin: null,
      locations: locations.filter((l) => l.id === "home"), pose: state?.pose ?? null, labels: true, dpr,
      font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
      ...guardLayers(g ? { spot: g.spot, marks: g.marks } : { spot: shown, marks: [] }),
    } : null,
    onClick: (p) => { if (!g) setSpot([p[0], p[1], spot?.[2] ?? state?.pose?.[2] ?? 0]); },
    onGrab: (_p, view, px) => {
      if (g || !spot) return false;
      const dpr = devicePixelRatio || 1;
      const [cx, cy] = view.toCanvas(spot[0], spot[1]);
      const [ax, ay] = view.toCanvas(spot[0] + Math.cos(spot[2]), spot[1] + Math.sin(spot[2]));
      const a = Math.atan2(ay - cy, ax - cx);
      const tip = [cx + Math.cos(a) * HEADING_PX * dpr, cy + Math.sin(a) * HEADING_PX * dpr];
      turning.current = Math.hypot(px[0] - tip[0]!, px[1] - tip[1]!) <= GRAB_PX * dpr;
      return turning.current;
    },
    onGrabMove: (p) => {
      if (turning.current && spot) setSpot([spot[0], spot[1], Math.atan2(p[1] - spot[1], p[0] - spot[0])]);
    },
    onGrabEnd: () => { turning.current = false; },
  });
  const start = () => {
    const at = where === "spot" && spot ? spot : null;
    const msg = { t: "guard_start" as const, where, x: at?.[0] ?? null, y: at?.[1] ?? null, yaw: at?.[2] ?? null,
      until: untilOf(until, new Date()), change: null };
    if (!link.act(msg)) toast(t("toast.someoneElse"), true);
  };

  return (
    <Panel title={t("guard.title")}>
      <div className={styles.scroll}>
        {g ? (
          <div className={styles.status} role="status">
            <div className={styles.phase}>
              <span className={`${styles.dot ?? ""} ${g.phase === "looking" ? styles.warn ?? "" : styles.go ?? ""}`} />
              {t(`guard.phase.${g.phase}` as UiKey)}
            </div>
            <div className={styles.line}>{line(g)}</div>
            <ThisTime changed={g.changed} className={styles.hint} />
          </div>
        ) : (
          <>
            <p className={styles.hint}>{t("guard.about")}</p>
            <div className={styles.line}>{t("guard.where")}</div>
            <div className={patrol.seg} role="radiogroup" aria-label={t("guard.where")}>
              {(["dock", "spot"] as const).map((w) => (
                <button key={w} role="radio" aria-checked={where === w} className={where === w ? patrol.on : ""}
                  onClick={() => setWhere(w)}>{t(`guard.where.${w}`)}</button>
              ))}
            </div>
          </>
        )}
        {(g?.spot || (!g && where === "spot")) && (
          <div className={own.mapBox}>
            <canvas ref={mc.canvas} {...mc.handlers} />
            {!g && <div className={own.mapHint}>{t(spot ? "guard.spotHint" : "guard.spotNone")}</div>}
          </div>
        )}
        {!g && (
          <label className={own.until}>
            <span>{t("guard.until")}</span>
            <select className="field" value={until} onChange={(e) => setUntil(e.target.value as UntilChoice)}>
              {UNTIL.map((u) => <option key={u} value={u}>{t(`guard.until.${u}`)}</option>)}
            </select>
          </label>
        )}
        <div>
          {g ? (
            <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "guard_stop" })}>{t("guard.stop")}</button>
          ) : (
            <button className="btn primary" disabled={!canAct || (where === "spot" && !spot)} onClick={start}>
              {t("guard.start")}
            </button>
          )}
        </div>
      </div>
    </Panel>
  );
}

/** While it stands guard: where, how it is doing, until when, and a way to stop it. */
export function GuardBanner({ onOpen }: { onOpen: () => void }) {
  const { t } = useI18n();
  const link = useLink();
  const line = useLine();
  const { state } = useRobot();
  const g = state?.guard;
  if (!g) return null;
  return (
    <div className={`glass ${patrol.banner}`} role="status">
      <div className={patrol.bannerHead}>{t("guard.banner", { phase: t(`guard.phase.${g.phase}` as UiKey) })}</div>
      <div className={patrol.nowLine}>{line(g)}</div>
      <div className={patrol.acts}>
        <button className="btn" onClick={onOpen}>{t("guard.open")}</button>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "guard_stop" })}>{t("guard.stop")}</button>
      </div>
    </div>
  );
}
