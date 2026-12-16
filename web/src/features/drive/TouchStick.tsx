import { useRef, useState, type PointerEvent } from "react";
import { useI18n } from "../../i18n";
import styles from "./touchstick.module.css";
import type { DriveControls } from "./useDriveKeys";

const EDGE = 22; // px from the pad's rim the thumb stops (52 px of travel on the usual 148 px pad)

/**
 * Touch driving: push the thumb the way to go, as far as you want to go fast; let go and the robot stops.
 * Up is forward, sideways turns; pulling back reverses (and steers like a car, as the keys do). The thumb
 * follows the finger from where it touched and springs back to the middle when let go. Inputs are sent ten
 * times a second like held keys, so a lost connection stops the robot just the same.
 */
/** locked: someone else drives, or there is no robot; the stick is grayed and does not move. */
export function TouchStick({ drive, note, locked }: { drive: DriveControls; note: { text: string; tone: "" | "warn" | "ok" };
  locked: boolean }) {
  const { t } = useI18n();
  const base = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<[number, number] | null>(null);

  const follow = (e: PointerEvent<HTMLDivElement>) => {
    const r = base.current!.getBoundingClientRect();
    const travel = r.width / 2 - EDGE; // the pad is smaller on a narrow phone
    let dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
    const d = Math.hypot(dx, dy);
    if (d > travel) { dx *= travel / d; dy *= travel / d; }
    setAt([dx, dy]);
    drive.setStick([dx / travel, -dy / travel]);
  };
  const grab = (e: PointerEvent<HTMLDivElement>) => {
    if (locked || !drive.startDriving()) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    follow(e);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) follow(e);
  };
  const letGo = () => {
    setAt(null);
    drive.setStick(null);
  };

  return (
    <div className={styles.wrap} aria-disabled={locked}>
      <div ref={base} className={`glass ${styles.base} ${at ? styles.held : ""}`} role="application" data-tip="drive"
        aria-label={t("stick.label")} onPointerDown={grab} onPointerMove={move} onPointerUp={letGo}
        onPointerCancel={letGo} onLostPointerCapture={letGo}>
        <span className={`${styles.tick} ${styles.n}`} />
        <span className={`${styles.tick} ${styles.s}`} />
        <span className={`${styles.tick} ${styles.w}`} />
        <span className={`${styles.tick} ${styles.e}`} />
        <div className={styles.thumb} style={at ? { transform: `translate(${at[0]}px, ${at[1]}px)`, transition: "none" } : undefined} />
      </div>
      <button className={`chip glass ${styles.stop}`} disabled={locked} onClick={drive.stop}>{t("stick.stop")}</button>
      <div role="status" className={[styles.note, note.tone && styles[note.tone]].filter(Boolean).join(" ")}>{note.text}</div>
    </div>
  );
}
