import { useI18n } from "../../i18n";
import styles from "./still.module.css";

/** When a picture was taken: the time, with the day unless it is today. */
export function clock(taken: number, lang: string): string {
  const d = new Date(taken * 1000);
  const time = { hour: "2-digit", minute: "2-digit", hour12: false } as const;
  return d.toLocaleString(lang, d.toDateString() === new Date().toDateString() ? time : { month: "numeric", day: "numeric", ...time });
}

/** Over a resting camera's last picture: what a tap does. The camera's name, with when it was taken, is beside it. */
export function LookLive() {
  const { t } = useI18n();
  return <i className={styles.look}>{t("cam.live")}</i>;
}
