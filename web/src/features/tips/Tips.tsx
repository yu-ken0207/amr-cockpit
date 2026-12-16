import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useI18n, type UiKey } from "../../i18n";
import { isCharging, useFeature, useRobot } from "../../state/robot";
import { useLayout } from "../../ui/useLayout";
import type { DriveControls } from "../drive/useDriveKeys";
import { markDone, onTips, saveTips, showTour, tipNow, tipsSaved, tourSteps, type TipContext, type TipId } from "./tips";
import styles from "./tips.module.css";

const STOP_SHOWN_S = 12; // the last tip goes once read
type Box = { x: number; y: number; w: number; h: number };

/** Where the control a tip is about sits on the screen (`data-tip` on it), or null when it is not shown. */
function boxOf(id: TipId): Box | null {
  const el = document.querySelector(`[data-tip="${id === "stop" ? "estop" : id}"]`);
  const r = el?.getBoundingClientRect();
  return r && r.width > 0 && r.height > 0 ? { x: r.left, y: r.top, w: r.width, h: r.height } : null;
}

function useBox(id: TipId | null): Box | null {
  const [box, setBox] = useState<Box | null>(null);
  useEffect(() => {
    if (!id) { setBox(null); return; }
    const measure = () => setBox((b) => {
      const n = boxOf(id);
      return b && n && Math.abs(b.x - n.x) + Math.abs(b.y - n.y) + Math.abs(b.w - n.w) < 1 ? b : n;
    });
    measure();
    const timer = setInterval(measure, 300); // layouts move (the mini map, a banner): follow them
    addEventListener("resize", measure);
    return () => { clearInterval(timer); removeEventListener("resize", measure); };
  }, [id]);
  return box;
}

export const useTipsSaved = () => useSyncExternalStore(onTips, tipsSaved);

/** The first-drive tour, and after it one tip at a time beside the control it is about. `onTour` says when the tour
 *  is open: driving keys wait meanwhile. */
export function Tips({ drive, modal, onTour }: { drive: DriveControls; modal: boolean; onTour: (open: boolean) => void }) {
  const { t } = useI18n();
  const { state, connected, mayRun, canAct } = useRobot();
  const hasDock = useFeature("docking");
  const { touch, compact } = useLayout();
  const saved = useTipsSaved();
  const charging = isCharging(state?.status?.power);
  const st = state?.status;
  const ctx: TipContext = {
    mayRun, canAct, hasDock, charging, estop: !!state?.estop,
    moving: !!(state?.teleop.sent[0] || state?.teleop.sent[1]),
    busy: !!(state?.patrol || state?.guard || state?.route || state?.follow || state?.guide || st?.command
      || (state?.sentry && state.sentry.phase !== "paused")),
  };
  const touring = connected && !!state && !modal && showTour(saved, ctx);
  useEffect(() => { onTour(touring); }, [touring, onTour]);

  // what has been done: left the dock, driven, stopped (or read long enough)
  const wasCharging = useRef(charging);
  const anyKey = drive.keys.up || drive.keys.down || drive.keys.left || drive.keys.right;
  useEffect(() => {
    const s = tipsSaved();
    if (!s.tour) { wasCharging.current = charging; return; }
    let next = s;
    if (hasDock && wasCharging.current && !charging) next = markDone(next, "depart");
    if (anyKey && canAct) next = markDone(markDone(next, "depart"), "drive");
    if (drive.braking && next.done.includes("drive")) next = markDone(next, "stop");
    wasCharging.current = charging;
    if (next !== s) saveTips(next);
  }, [charging, anyKey, canAct, drive.braking, hasDock]);

  const tip = !touring && !modal && connected ? tipNow(saved, ctx) : null;
  useEffect(() => {
    if (tip !== "stop") return;
    const id = setTimeout(() => saveTips(markDone(tipsSaved(), "stop")), STOP_SHOWN_S * 1000);
    return () => clearTimeout(id);
  }, [tip]);

  if (touring) return <Tour steps={tourSteps(hasDock)} touch={touch || compact} />;
  if (!tip) return null;
  const finger = touch || compact;
  const key: UiKey = tip === "drive" ? (finger ? "tip.drive.stick" : drive.pad ? "tip.drive.pad" : "tip.drive")
    : tip === "stop" && finger ? "tip.stop.touch" : `tip.${tip}`;
  return <Bubble id={tip} text={t(key)} />;
}

function Bubble({ id, text }: { id: TipId; text: string }) {
  const { t } = useI18n();
  const box = useBox(id);
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => { if (ref.current) setW(ref.current.offsetWidth); }, [box?.w, text]);
  if (!box) return null;
  const below = box.y < 140; // the top bar: under it
  // keep the whole bubble on screen; the arrow still points at the control
  const anchor = box.x + box.w / 2;
  const left = Math.min(Math.max(12, anchor - w / 2), innerWidth - w - 12);
  const arrow = Math.min(Math.max(16, anchor - left), w - 16);
  return (
    <div ref={ref} className={`${styles.bubble} ${below ? styles.below : ""}`} role="status"
      style={{ left, top: below ? box.y + box.h + 12 : box.y - 12, visibility: w ? "visible" : "hidden", ["--arrow" as string]: `${arrow}px` }}>
      <span>{text}</span>
      <button className={styles.ok} aria-label={t("tip.dismiss")} onClick={() => saveTips(markDone(tipsSaved(), id))}>✕</button>
      <button className={styles.off} onClick={() => saveTips({ ...tipsSaved(), off: true })}>{t("tip.off")}</button>
    </div>
  );
}

function Tour({ steps, touch }: { steps: TipId[]; touch: boolean }) {
  const { t } = useI18n();
  const [i, setI] = useState(0);
  const id = steps[Math.min(i, steps.length - 1)]!;
  const box = useBox(id);
  const last = i >= steps.length - 1;
  const end = () => saveTips({ ...tipsSaved(), tour: true });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") end();
      else if (e.key === "Enter") { if (last) end(); else setI(i + 1); }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });
  const pad = 8;
  const cardW = Math.min(340, innerWidth - 24);
  const card = box
    ? (() => {
      const above = box.y + box.h / 2 > innerHeight / 2;
      const left = Math.min(Math.max(12, box.x + box.w / 2 - cardW / 2), innerWidth - cardW - 12);
      return above ? { left, bottom: innerHeight - box.y + pad + 14 } : { left, top: box.y + box.h + pad + 14 };
    })()
    : { left: (innerWidth - cardW) / 2, top: innerHeight / 2 - 90 };
  const body = (touch && id !== "depart" ? `tour.${id}.touch` : `tour.${id}`) as UiKey;
  return (
    <div className={styles.tour} role="dialog" aria-modal="true" aria-label={t("tour.label")}>
      {box ? <div className={styles.spot} style={{ left: box.x - pad, top: box.y - pad, width: box.w + 2 * pad, height: box.h + 2 * pad }} />
        : <div className={styles.shade} />}
      <div className={`glass ${styles.card}`} style={{ width: cardW, ...card }}>
        <div className="dim">{t("tour.step", { n: i + 1, total: steps.length })}</div>
        <h3>{t(`tour.${id}.title` as UiKey)}</h3>
        <p>{t(body)}</p>
        <div className={styles.actions}>
          {!last && <button className="btn" onClick={end}>{t("tour.skip")}</button>}
          {i > 0 && <button className="btn" onClick={() => setI(i - 1)}>{t("tour.back")}</button>}
          <button className="btn go" autoFocus onClick={() => (last ? end() : setI(i + 1))}>{t(last ? "tour.done" : "tour.next")}</button>
        </div>
      </div>
    </div>
  );
}
