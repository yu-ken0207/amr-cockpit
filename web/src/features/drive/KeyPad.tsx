import type { PointerEvent } from "react";
import type { DriveKeys } from "../../api/protocol";
import { useI18n } from "../../i18n";
import type { DriveControls } from "./useDriveKeys";
import styles from "./keypad.module.css";

interface Props {
  drive: DriveControls;
  note: { text: string; tone: "" | "warn" | "ok" };
  locked: boolean; // someone else drives, or there is no robot: the keys are grayed and do nothing
}

/** Key caps that light up while held, by the keyboard or the mouse: hold one to drive, let go to stop. */
export function KeyPad({ drive, note, locked }: Props) {
  const { t } = useI18n();
  const { keys, slow, braking } = drive;
  const hold = (k: keyof DriveKeys) => ({
    onPointerDown: (e: PointerEvent<HTMLButtonElement>) => {
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      drive.press(k, true);
    },
    onPointerUp: () => drive.press(k, false),
    onPointerCancel: () => drive.press(k, false),
    onLostPointerCapture: () => drive.press(k, false),
  });
  // tabIndex -1: these are for the mouse; the keyboard has its own keys (Space on a focused button would brake twice)
  const key = (label: string, k: keyof DriveKeys) => (
    <button tabIndex={-1} className={[styles.key, keys[k] && styles.on].filter(Boolean).join(" ")} {...hold(k)}>{label}</button>
  );
  return (
    <div className={`glass ${styles.pad}`} aria-disabled={locked} data-tip="drive">
      <div className={styles.row}>{key("W", "up")}</div>
      <div className={styles.row}>{key("A", "left")}{key("S", "down")}{key("D", "right")}</div>
      <div className={styles.row}>
        <button tabIndex={-1} aria-pressed={slow} className={[styles.key, styles.mid, slow && styles.on].filter(Boolean).join(" ")}
          onClick={drive.toggleSlow}>{t("keys.slow")}</button>
        <button tabIndex={-1} className={[styles.key, styles.wide, styles.brake, braking && styles.on].filter(Boolean).join(" ")}
          onClick={drive.brake}>{t("keys.stop")}</button>
      </div>
      <div role="status" className={[styles.note, note.tone && styles[note.tone]].filter(Boolean).join(" ")}>{note.text}</div>
    </div>
  );
}
