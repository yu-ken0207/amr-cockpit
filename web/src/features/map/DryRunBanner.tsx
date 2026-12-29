import { useEffect, useState } from "react";
import type { ClientMsg, DryRunLive } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import styles from "./map.module.css";

/** The real robot sent the way a dry run tried (dry_run.py): only when someone asks, never by itself. */
function realCommand(d: DryRunLive): ClientMsg {
  const r = d.request;
  if (r.kind === "point") return { t: "goto_pose", x: r.x ?? 0, y: r.y ?? 0, yaw: r.yaw ?? null, name: r.name, via: [] };
  if (r.kind === "place") return { t: "goto", id: r.place ?? "" };
  if (r.kind === "home") return { t: "home" };
  return { t: "patrol_start", route: r.route ?? "" };
}

function clock(s: number): string {
  const m = Math.floor(s / 60);
  return m ? `${m}:${String(Math.round(s % 60)).padStart(2, "0")}` : `${Math.round(s)} s`;
}

/** A movement tried on the robot's twin first: how it goes, how it went, the twin's camera while it drives. */
export function DryRunBanner() {
  const { t, note } = useI18n();
  const { state, canAct } = useRobot();
  const link = useLink();
  const toast = useToast();
  const d = state?.dry_run ?? null;
  const [now, setNow] = useState(() => Date.now());
  const running = !!d && d.ended == null;
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [running]);
  if (!d) return null;

  const goReal = () => {
    if (!link.act(realCommand(d))) { toast(t("toast.someoneElse"), true); return; }
    void api.endDryRun();
    toast(t("dry.sent", { name: d.name }));
  };
  const head = d.phase === "done"
    ? t(d.ok ? "dry.ok" : "dry.failed", { name: d.name })
    : t(`dry.phase.${d.phase}` as const, { name: d.name });
  const sub = d.phase === "done"
    ? [d.ok ? "" : note(d.note), t("dry.summary", { distance: d.distance.toFixed(1), time: clock(d.seconds ?? 0) }),
      d.retries ? t("dry.retries", { n: d.retries }) : ""]
      .filter(Boolean).join(t("sep"))
    : d.phase === "starting" ? t("dry.startingHint")
      : t("dry.summary", { distance: d.distance.toFixed(1), time: clock((now / 1000) - d.started) });

  return (
    <div className={`glass ${styles.banner} ${styles.dryBanner}`} role="status">
      <div className={styles.dryHead}>
        <div className={styles.arrow} aria-hidden>{d.phase === "done" ? (d.ok ? "✓" : "!") : "◎"}</div>
        <div className={styles.bannerText}>
          <b>{head}</b>
          <span>{sub}</span>
        </div>
      </div>
      {d.stops.length > 0 && (
        <ol className={styles.dryStops}>
          {d.stops.map((s, i) => (
            <li key={i} className={styles[`dry_${s.state}`]}>
              {s.home ? t("label.charger") : s.name}{s.state === "skipped" && s.note ? `${t("colon")}${note(s.note)}` : ""}
              {s.retried ? t("dry.retried") : ""}
            </li>
          ))}
        </ol>
      )}
      {d.phase === "driving" && <img className={styles.dryCam} src="api/twin/stream/front" alt={t("twin.twin")} />}
      <div className={styles.dryButtons}>
        {running ? (
          <button className="btn" onClick={() => void api.endDryRun()}>{t("dry.stop")}</button>
        ) : (
          <>
            <button className="btn" onClick={() => void api.endDryRun()}>{t("dry.close")}</button>
            <button className={`btn ${d.ok ? "primary" : ""}`} disabled={!canAct} onClick={goReal}>
              {t(d.ok ? "dry.go" : "dry.goAnyway")}
            </button>
          </>
        )}
      </div>
    </div>
  );
}
