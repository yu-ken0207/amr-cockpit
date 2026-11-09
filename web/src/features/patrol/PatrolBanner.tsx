import type { ClientMsg } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState, useRouteSummary } from "../map/mapState";
import styles from "./patrol.module.css";

const SHOWN = 5; // stops shown in the strip, around the current one

/** While a patrol runs: which stop, how far, and pause / skip / end. Replaces the navigation banner. */
export function PatrolBanner() {
  const { t, note } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state } = useRobot();
  const ms = useMapState();
  const summary = useRouteSummary();
  const p = state?.patrol;
  if (!p) return null;
  const act = (msg: ClientMsg) => { if (!link.act(msg)) toast(t("toast.someoneElse"), true); };
  const cur = p.stops[p.index];
  const paused = p.phase === "paused";
  const line = paused ? t("patrol.banner.paused", { why: note(p.paused) })
    : p.phase === "going_home" ? t("patrol.banner.home")
      : p.phase === "looking" ? t("patrol.banner.looking")
      : p.phase === "covering" ? t("patrol.banner.covering")
      : p.phase === "at_stop" ? t("patrol.banner.atStop", { n: p.index + 1, name: cur?.name ?? "" })
        : t("patrol.banner.toStop", { n: p.index + 1, name: cur?.name ?? "" });
  const moving = !paused && (p.phase === "driving" || p.phase === "going_home");
  const from = Math.max(0, Math.min(p.index - 2, p.stops.length - SHOWN));
  const shown = p.stops.slice(from, from + SHOWN);

  return (
    <div className={`glass ${styles.banner}`} role="status">
      <div className={styles.bannerHead}>
        <span className={`${styles.live} ${paused ? styles.paused : ""}`} />
        {t(p.trial ? "patrol.banner.trial" : "patrol.banner.title", { name: p.name })}
        <span className={styles.spacer} />
        {p.trial && <span className={`${styles.chip} ${styles.blue}`} style={{ margin: 0 }}>{t("patrol.banner.trialHint")}</span>}
      </div>
      <div className={styles.steps}>
        {shown.map((s, k) => {
          const i = from + k;
          const cls = s.state === "reached" ? styles.done : s.state === "skipped" ? styles.skip : i === p.index && p.phase !== "going_home" ? styles.now : "";
          return (
            <div key={s.id} style={{ display: "contents" }}>
              {k > 0 && <div className={`${styles.link} ${s.state === "reached" ? styles.done : ""}`} />}
              <div className={`${styles.step} ${cls}`}>
                <b>{s.state === "reached" ? "✓" : s.state === "skipped" ? "✕" : i + 1}</b>
                <span>{s.name}</span>
              </div>
            </div>
          );
        })}
        <div className={styles.link} />
        <div className={`${styles.step} ${p.phase === "going_home" ? styles.now : ""}`}><b style={{ color: "var(--go)" }}>⌂</b><span>{t("patrol.banner.home")}</span></div>
      </div>
      <div className={styles.nowLine}>
        {line}{moving && ms.route ? <em> · {summary(ms.route)}</em> : null}
        {p.findings > 0 && <span className={styles.found}>{t("patrol.banner.found", { n: p.findings })}</span>}
      </div>
      <div className={styles.acts}>
        {paused
          ? <button className="btn primary" onClick={() => act({ t: "patrol_resume" })}>{t("patrol.resume")}</button>
          : <button className="btn" onClick={() => act({ t: "patrol_pause" })}>{t("patrol.pause")}</button>}
        <button className="btn" disabled={p.phase === "going_home"} onClick={() => act({ t: "patrol_skip" })}>{t("patrol.skip")}</button>
        <button className={`btn ${styles.danger}`} onClick={() => act({ t: "patrol_end" })}>{t("patrol.end")}</button>
      </div>
    </div>
  );
}
