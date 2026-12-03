import { useEffect, useRef } from "react";
import { useI18n } from "../../i18n";
import { useCaps, useRobot } from "../../state/robot";
import type { DriveControls } from "../drive/useDriveKeys";
import { sectorDistances, zoneColor, type Sector } from "./radar";
import styles from "./gauges.module.css";

const DIRS: Record<Sector, number> = { front: -Math.PI / 2, right: 0, back: Math.PI / 2, left: Math.PI };

/** Top speed and steering, as sliders. */
export function DriveSliders({ drive }: { drive: DriveControls }) {
  const { t } = useI18n();
  const caps = useCaps();
  return (
    <>
      <label className={styles.line} title={t("gauge.maxSpeed.hint")}>
        <span>{t("gauge.maxSpeed")}</span>
        <input type="range" min={0.05} max={caps?.max_linear ?? 0.3} step={0.05} value={drive.maxV}
          onChange={(e) => drive.setMaxV(+e.target.value)} />
        <b className="num">{t("gauge.speedValue", { cm: Math.round(drive.maxV * 100) })}</b>
      </label>
      <label className={styles.line}>
        <span>{t("gauge.turn")}</span>
        <input type="range" min={0.1} max={Math.min(1.2, caps?.max_angular ?? 1.2)} step={0.05} value={drive.maxW}
          onChange={(e) => drive.setMaxW(+e.target.value)} />
        <b className="num">{t("gauge.turnValue", { deg: Math.round((drive.maxW * 180) / Math.PI) })}</b>
      </label>
    </>
  );
}

/** Bottom right: actual speed, throttle, obstacle radar, top speed and steering sliders; `compact` (a phone):
 *  speed and the nearest obstacle only (the sliders are in the top bar's menu). */
export function Gauges({ drive, compact = false }: { drive: DriveControls; compact?: boolean }) {
  const { t } = useI18n();
  const { state } = useRobot();
  const caps = useCaps();
  const radar = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const g = radar.current?.getContext("2d");
    if (!g || !state || !caps) return;
    const W = g.canvas.width, m = W / 2;
    g.clearRect(0, 0, W, W);
    const sd = sectorDistances(state.scan.concat(state.blind), caps.footprint);
    g.lineCap = "round";
    for (const [k, a] of Object.entries(DIRS) as [Sector, number][]) {
      g.strokeStyle = zoneColor(sd[k]);
      g.lineWidth = 12;
      g.beginPath(); g.arc(m, m, 80, a - 0.6, a + 0.6); g.stroke();
    }
    g.fillStyle = "rgba(245,245,247,.9)";
    g.beginPath(); g.roundRect(m - 22, m - 32, 44, 64, 12); g.fill();
    g.fillStyle = "#0a84ff";
    g.beginPath(); g.moveTo(m, m - 24); g.lineTo(m - 9, m - 10); g.lineTo(m + 9, m - 10); g.closePath(); g.fill();
  }, [state, caps]);

  const tp = state?.teleop;
  const speed = Math.round(Math.abs(state?.odom?.v ?? 0) * 100);
  const pct = tp && tp.max_v ? tp.sent[0] / tp.max_v : 0;
  const cl = state?.clearance ?? null;
  if (compact) {
    return (
      <div className={`glass ${styles.pill}`}>
        <div className={`num ${styles.speed}`}>{speed}</div>
        <div className={styles.unit}>cm/s</div>
        {caps?.lidar && (
          <div className={`num ${styles.near}`} style={{ color: cl != null && cl < 0.1 ? "var(--stop)" : undefined }}
            title={t("gauge.nearest")}>{cl == null ? "--" : `${Math.round(cl * 100)} cm`}</div>
        )}
      </div>
    );
  }
  return (
    <div className={`glass ${styles.card}`}>
      <div>
        <div className={`num ${styles.speed}`}>{speed}</div>
        <div className={styles.unit}>{t("gauge.speed")}</div>
        <div className={styles.throttle}>
          <i style={{
            left: `${pct >= 0 ? 50 : 50 + pct * 50}%`,
            width: `${Math.min(1, Math.abs(pct)) * 50}%`,
            background: pct < 0 || (tp && tp.scale < 1) ? "var(--warn)" : "var(--accent)",
          }} />
        </div>
      </div>
      {caps?.lidar && <canvas ref={radar} className={styles.radar} width={208} height={208} aria-hidden />}
      {caps?.lidar && (
        <div className={styles.line}>
          <span>{t("gauge.nearest")}</span>
          <b className="num" style={{ color: cl != null && cl < 0.1 ? "var(--stop)" : undefined }}>
            {cl == null ? "--" : `${Math.round(cl * 100)} cm`}
          </b>
        </div>
      )}
      <DriveSliders drive={drive} />
    </div>
  );
}
