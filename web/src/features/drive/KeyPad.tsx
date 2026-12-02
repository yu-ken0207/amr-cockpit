import { useI18n } from "../../i18n";
import type { DriveControls } from "./useDriveKeys";
import styles from "./keypad.module.css";

interface Props {
  drive: DriveControls;
  note: { text: string; tone: "" | "warn" | "ok" };
  locked: boolean; // someone else drives, or there is no robot: the keys are grayed and do nothing
}

/** Key caps that light up while held. */
export function KeyPad({ drive, note, locked }: Props) {
  const { t } = useI18n();
  const { keys, slow, braking } = drive;
  const key = (label: string, on: boolean, cls = "") =>
    <div className={[styles.key, cls, on && styles.on].filter(Boolean).join(" ")}>{label}</div>;
  return (
    <div className={`glass ${styles.pad}`} aria-disabled={locked}>
      <div className={styles.row}>{key("W", keys.up)}</div>
      <div className={styles.row}>{key("A", keys.left)}{key("S", keys.down)}{key("D", keys.right)}</div>
      <div className={styles.row}>
        {key(t("keys.slow"), slow, styles.mid)}
        {key(t("keys.stop"), braking, `${styles.wide} ${styles.brake}`)}
      </div>
      <div role="status" className={[styles.note, note.tone && styles[note.tone]].filter(Boolean).join(" ")}>{note.text}</div>
    </div>
  );
}
