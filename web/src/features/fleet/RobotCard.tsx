import { useEffect, useRef } from "react";
import type { FleetRobot } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { CameraView } from "../cameras/CameraView";
import { fetchStill, openFrames, type Frame } from "../cameras/frames";
import styles from "./fleet.module.css";

/** One robot of the fleet page: its front camera, how it is doing, and the way to its own page. */
export function RobotCard({ robot }: { robot: FleetRobot }) {
  const { t } = useI18n();
  const frame = useRef<Frame | undefined>(undefined);
  const { id, camera, online, at_rest: rests } = robot;
  useEffect(() => {
    if (!camera || !online) return;
    const from = `r/${encodeURIComponent(id)}/stream/${encodeURIComponent(camera)}`;
    let gone = false;
    const keep = (f: Frame) => { if (gone) { f.bitmap.close(); return; } frame.current?.bitmap.close(); frame.current = f; };
    if (rests) void fetchStill(`${from}/still`).then((f) => { if (f) keep(f); }); // looking at it live would wake its lidar
    const end = rests ? () => {} : openFrames(`${from}/frames?${Date.now()}`, keep);
    const stop = () => { gone = true; end(); };
    return () => { stop(); frame.current?.bitmap.close(); frame.current = undefined; };
  }, [id, camera, online, rests]);
  const state = robot.state === "driven" && robot.busy ? t("fleet.drivenBy", { name: robot.busy }) : t(`fleet.state.${robot.state}`);
  return (
    <section className={`glass ${styles.robot}`} aria-label={robot.name}>
      <div className={styles.view}>
        <CameraView latest={() => frame.current} />
        {(!camera || !online) && <p>{t(online ? "fleet.noCamera" : "fleet.state.offline")}</p>}
      </div>
      <div className={styles.robotFoot}>
        <div>
          <b>{robot.name}</b>
          <span className="dim" title={robot.reference ? t("fleet.reference") : undefined}>
            {state}{robot.battery != null && `${t("sep")}${robot.battery}%`}
          </span>
        </div>
        <a className="btn" href={`r/${id}/`}>{t("fleet.open")}</a>
      </div>
    </section>
  );
}
