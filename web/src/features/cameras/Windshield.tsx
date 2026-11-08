import { useEffect, useRef, useState, type MouseEvent } from "react";
import type { Detection, Pose, Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useCaps, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { settled, springStep, type Spring } from "../../ui/spring";
import { useMapState, useRouteSummary } from "../map/mapState";
import type { Route } from "../map/planner";
import { drawOverlay } from "./overlay";
import {
  coverTransform, densify, occluder, project, toMapFrame, toRobotFrame, uncoverTransform, unproject, type Px,
} from "./projection";
import styles from "./windshield.module.css";

const LINE_RESPONSE = 0.45; // seconds: how quickly the drawn path follows the steering
const ZONE_RANGE = 5; // m: paint keep-out zones this close on the floor
const ROUTE_RANGE = 12; // m: paint the route this far ahead
const BLOCKED = new Set(["zone_stop", "obstacle_stop"]);

/** Outlines of nearby keep-out zones in base_link, sampled every 5 cm so lens distortion bends them right. */
function zonesInRobotFrame(zones: Zone[], pose: Pose | null): Px[][] {
  if (!pose) return [];
  const out: Px[][] = [];
  for (const z of zones) {
    const cx = Math.min(Math.max(pose[0], z.x1), z.x2), cy = Math.min(Math.max(pose[1], z.y1), z.y2);
    if (Math.hypot(cx - pose[0], cy - pose[1]) > ZONE_RANGE) continue;
    const corners: Px[] = [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2], [z.x1, z.y1]];
    out.push(densify(corners.map((p) => toRobotFrame(pose, p))));
  }
  return out;
}

function routeInRobotFrame(route: Route | null, pose: Pose | null): Px[] | null {
  if (!route || !pose) return null;
  return densify(route.points.map((p) => toRobotFrame(pose, p))).filter(([x, y]) => Math.hypot(x, y) < ROUTE_RANGE);
}

/**
 * Front camera fills the screen like a windshield, the rear camera is the mirror; reversing swaps them.
 * Clicking the floor drops a pin there; "Go here" (or Enter) drives to it along the planned route.
 */
export function Windshield({ reversing }: { reversing: boolean }) {
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const caps = useCaps();
  const { camInfo } = useStatic();
  const { t } = useI18n();
  const ms = useMapState();
  const summary = useRouteSummary();
  const hasMap = useFeature("map");
  const hasNavigation = useFeature("navigation");
  const canPin = hasMap && hasNavigation;
  const canvas = useRef<HTMLCanvasElement>(null);
  const [streamKey, setStreamKey] = useState(Date.now());
  const latest = useRef({ state, reversing, zones: ms.zones, route: ms.route, pin: ms.pin });
  latest.current = { state, reversing, zones: ms.zones, route: ms.route, pin: ms.pin };

  const front = caps?.cameras.find((c) => c.role === "front");
  const back = caps?.cameras.find((c) => c.role === "back");
  const main = reversing && back ? back : front;
  const mirror = main === front ? back : front;
  const mainInfo = main ? camInfo[main.id] : undefined;
  const mirrored = main?.role === "back";

  useEffect(() => link.onOpen(() => setStreamKey(Date.now())), [link]);

  useEffect(() => {
    if (!caps || !main || !mainInfo) return;
    const info = mainInfo;
    const labels: Record<Detection["label"], string> = {
      person: t("label.person"), shelf: t("label.shelf"), charger: t("label.charger"), door: t("label.door"), object: t("label.object"),
    };
    let v: Spring = { value: 0, velocity: 0 }, w: Spring = { value: 0, velocity: 0 };
    let last = performance.now(), frame = 0;
    let drawn: unknown[] = [];
    const font = getComputedStyle(document.body).fontFamily;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const c = canvas.current, g = c?.getContext("2d");
      const { state: s, reversing: rev, zones: zs, route, pin } = latest.current;
      if (!c || !g || !s) return;
      const dt = (now - last) / 1000;
      last = now;
      const autonomous = !!s.status?.command && !!s.odom;
      const [tv, tw] = autonomous ? [s.odom!.v, s.odom!.w] : s.teleop.sent;
      const pose = s.pose && robotPose.step(now, s.pose, s.odom);
      const calm = settled(v, tv) && settled(w, tw) && robotPose.settled;
      v = springStep(v, tv, dt, LINE_RESPONSE);
      w = springStep(w, tw, dt, LINE_RESPONSE);
      const dpr = devicePixelRatio || 1, W = Math.round(innerWidth * dpr), H = Math.round(innerHeight * dpr);
      const resized = c.width !== W || c.height !== H;
      const inputs = [s, zs, route, pin];
      if (calm && !resized && inputs.every((x, i) => x === drawn[i])) return; // nothing changed on screen
      drawn = inputs;
      if (resized) { c.width = W; c.height = H; }
      drawOverlay({
        g, W, H, dpr, cam: main, info, footprint: caps.footprint, reversing: rev,
        v: v.value, w: w.value,
        tone: s.teleop.note && BLOCKED.has(s.teleop.note.code) ? "blocked" : tv !== 0 || tw !== 0 ? "drive" : "idle",
        zones: zonesInRobotFrame(zs, pose),
        route: routeInRobotFrame(route, pose),
        pin: pin && pose ? toRobotFrame(pose, pin) : null,
        scan: s.scan,
        hidden: occluder(s.scan, main),
        reverseLimit: caps.rear_blind_spot ? s.teleop.reverse_budget : null,
        detection: s.detection, labels, font,
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [caps, main, mainInfo, t]);

  const dropPin = (e: MouseEvent<HTMLCanvasElement>) => {
    const pose = state?.pose;
    if (!canPin || !main || !mainInfo || !pose) return;
    const img = uncoverTransform(mainInfo, innerWidth, innerHeight, mirrored)([e.clientX, e.clientY]);
    const floor = unproject(main, mainInfo, img[0], img[1]);
    if (!floor) { toast(t("click.floor")); return; }
    ms.setPin(toMapFrame(pose, floor));
    toast(t("toast.pinFloor"));
  };

  // "Go here" sits above the pin on screen and follows it as the robot moves.
  let chip: Px | null = null;
  if (ms.pin && !ms.nav && state?.pose && main && mainInfo) {
    const img = project(main, mainInfo, ...toRobotFrame(state.pose, ms.pin));
    const at = img && coverTransform(mainInfo, innerWidth, innerHeight, mirrored)(img);
    if (at && at[0] > 0 && at[0] < innerWidth && at[1] > 0 && at[1] < innerHeight) chip = at;
  }

  const cls = (cam: typeof front, isMain: boolean) =>
    [styles.cam, isMain ? styles.main : styles.mirror, cam?.role === "back" && styles.flipped].filter(Boolean).join(" ");
  return (
    <>
      {front && <img className={cls(front, main === front)} src={`/stream/${front.id}?${streamKey}`} alt="" />}
      {back && <img className={cls(back, main === back)} src={`/stream/${back.id}?${streamKey}`} alt="" />}
      <canvas ref={canvas} className={`${styles.overlay} ${canPin ? styles.clickable : ""}`} onClick={dropPin} />
      {chip && (
        <div className={styles.pinActions} style={{ left: chip[0], top: chip[1] }}>
          <button className={styles.goChip} disabled={!canAct || !ms.route} onClick={ms.goPin}>
            <b>{t("click.go")}</b>
            <span>{ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…"}</span>
          </button>
          <button className={styles.removePin} title={t("click.cancel")} aria-label={t("click.cancel")}
            onClick={() => ms.setPin(null)}>✕</button>
        </div>
      )}
      {mirror && <div className={styles.mirrorTag}>{t(mirror.role === "back" ? "cam.rear" : "cam.front")}</div>}
      <div className={styles.vignette} />
      {reversing && back && <div className={styles.reverseBadge}>{t("cam.reversing")}</div>}
    </>
  );
}
