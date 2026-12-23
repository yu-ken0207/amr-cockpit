import { useEffect, useRef } from "react";
import type { FleetRobot } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { CameraView } from "../cameras/CameraView";
import { openFrames, type Frame } from "../cameras/frames";
import { STATE_COLOR } from "./FleetMap";
import styles from "./fleet.module.css";

/** One robot of the fleet page: its front camera, how it is doing, and the way to its own page. */
export function RobotCard({ robot }: { robot: FleetRobot }) {
  const { t } = useI18n();
  const frame = useRef<Frame | undefined>(undefined);
  const { id, camera, online } = robot;
  useEffect(() => {
    if (!camera || !online) return;
    const stop = openFrames(`r/${encodeURIComponent(id)}/stream/${encodeURIComponent(camera)}/frames?${Date.now()}`,
      (f) => { frame.current?.bitmap.close(); frame.current = f; });
    return () => { stop(); frame.current?.bitmap.close(); frame.current = undefined; };
  }, [id, camera, online]);
  const state = robot.state === "driven" && robot.busy ? t("fleet.drivenBy", { name: robot.busy }) : t(`fleet.state.${robot.state}`);
  return (
    <section className={`glass ${styles.robot}`} aria-label={robot.name}>
      <div className={styles.view}>
        <CameraView latest={() => frame.current} />
        {(!camera || !online) && <p>{t(online ? "fleet.noCamera" : "fleet.state.offline")}</p>}
      </div>
      <div className={styles.robotFoot}>
        <span className={styles.dot} style={{ background: STATE_COLOR[robot.state] }} />
        <div>
          <b>{robot.name}</b>
          <span className="dim" title={robot.reference ? t("fleet.reference") : undefined}>
            {state}{robot.battery != null && ` · ${robot.battery}%`}
          </span>
        </div>
        <a className="btn" href={`r/${id}/`}>{t("fleet.open")}</a>
      </div>
    </section>
  );
}
