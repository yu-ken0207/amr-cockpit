import { useI18n } from "../../i18n";
import { angleDiff } from "./mapView";
import styles from "./map.module.css";
import { SIDES } from "./pin";

const CLOCKWISE = [4, 3, 2, 1, 0, 7, 6, 5].map((i) => SIDES[i]!); // from the left, round by the top

/** Which way the robot faces at a place: arrows as on the map. `value` null: as it arrives, when `auto` is given. */
export function Facing({ value, onPick, auto }: { value: number | null; onPick: (yaw: number | null) => void; auto?: boolean }) {
  const { t } = useI18n();
  const near = value == null ? null : SIDES.reduce((a, b) => (Math.abs(angleDiff(Number(b.yaw), value)) < Math.abs(angleDiff(Number(a.yaw), value)) ? b : a));
  return (
    <div className={styles.facing} role="group" aria-label={t("places.facing")}>
      {auto && <button type="button" aria-pressed={value == null} onClick={() => onPick(null)}>{t("places.facing.auto")}</button>}
      {CLOCKWISE.map((s) => {
        const says = t("places.facing.to", { side: t(`places.side.${s.key}`) });
        return (
          <button key={s.key} type="button" aria-pressed={near === s} aria-label={says} onClick={() => onPick(Number(s.yaw))}>
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden style={{ transform: `rotate(${-Number(s.yaw)}rad)` }}>
              <path d="M4 12h15M13 6l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        );
      })}
    </div>
  );
}
