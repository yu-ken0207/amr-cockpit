import { useEffect, useRef, useState } from "react";
import type { Detection, Pose, Zone } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot, useStatic } from "../../state/robot";
import { settled, springStep, type Spring } from "../../ui/spring";
import { useMapState } from "../map/mapState";
import { drawOverlay } from "./overlay";
import type { Px } from "./projection";
import styles from "./windshield.module.css";

const LINE_RESPONSE = 0.45; // seconds: how quickly the drawn path follows the steering
const ZONE_RANGE = 5; // m: paint keep-out zones this close on the floor
const BLOCKED = new Set(["zone_stop", "obstacle_stop"]);

/** Outlines of nearby keep-out zones in base_link, sampled every 5 cm so lens distortion bends them right. */
function zonesInRobotFrame(zones: Zone[], pose: Pose | null): Px[][] {
  if (!pose) return [];
  const [px, py, yaw] = pose, c = Math.cos(yaw), s = Math.sin(yaw);
  const out: Px[][] = [];
  for (const z of zones) {
    const cx = Math.min(Math.max(px, z.x1), z.x2), cy = Math.min(Math.max(py, z.y1), z.y2);
    if (Math.hypot(cx - px, cy - py) > ZONE_RANGE) continue;
    const corners: Px[] = [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2], [z.x1, z.y1]];
    const line: Px[] = [];
    for (let i = 0; i < 4; i++) {
      const [ax, ay] = corners[i]!, [bx, by] = corners[i + 1]!;
      const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, by - ay) / 0.05));
      for (let k = 0; k <= n; k++) {
        const wx = ax + ((bx - ax) * k) / n - px, wy = ay + ((by - ay) * k) / n - py;
        line.push([c * wx + s * wy, -s * wx + c * wy]);
      }
    }
    out.push(line);
  }
  return out;
}

/** Front camera fills the screen like a windshield, the rear camera is the mirror; reversing swaps them. */
export function Windshield({ reversing }: { reversing: boolean }) {
  const link = useLink();
  const { state } = useRobot();
  const caps = useCaps();
  const { camInfo } = useStatic();
  const { t } = useI18n();
  const canvas = useRef<HTMLCanvasElement>(null);
  const [streamKey, setStreamKey] = useState(Date.now());
  const { zones } = useMapState();
  const latest = useRef({ state, reversing, zones });
  latest.current = { state, reversing, zones };

  const front = caps?.cameras.find((c) => c.role === "front");
  const back = caps?.cameras.find((c) => c.role === "back");
  const main = reversing && back ? back : front;
  const mirror = main === front ? back : front;

  useEffect(() => link.onOpen(() => setStreamKey(Date.now())), [link]);

  useEffect(() => {
    if (!caps || !main) return;
    const info = camInfo[main.id];
    if (!info) return;
    const labels: Record<Detection["label"], string> = {
      person: t("label.person"), shelf: t("label.shelf"), charger: t("label.charger"), door: t("label.door"), object: t("label.object"),
    };
    let v: Spring = { value: 0, velocity: 0 }, w: Spring = { value: 0, velocity: 0 };
    let last = performance.now(), frame = 0, lastState: unknown = null;
    const font = getComputedStyle(document.body).fontFamily;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const c = canvas.current, g = c?.getContext("2d");
      const { state: s, reversing: rev, zones: zs } = latest.current;
      if (!c || !g || !s) return;
      const dt = (now - last) / 1000;
      last = now;
      const autonomous = !!s.status?.command && !!s.odom;
      const [tv, tw] = autonomous ? [s.odom!.v, s.odom!.w] : s.teleop.sent;
      const calm = settled(v, tv) && settled(w, tw);
      v = springStep(v, tv, dt, LINE_RESPONSE);
      w = springStep(w, tw, dt, LINE_RESPONSE);
      const dpr = devicePixelRatio || 1, W = Math.round(innerWidth * dpr), H = Math.round(innerHeight * dpr);
      const resized = c.width !== W || c.height !== H;
      if (calm && !resized && s === lastState) return; // nothing changed on screen
      lastState = s;
      if (resized) { c.width = W; c.height = H; }
      drawOverlay({
        g, W, H, dpr, cam: main, info, footprint: caps.footprint, reversing: rev,
        v: v.value, w: w.value,
        tone: s.teleop.note && BLOCKED.has(s.teleop.note.code) ? "blocked" : tv !== 0 || tw !== 0 ? "drive" : "idle",
        zones: zonesInRobotFrame(zs, s.pose),
        reverseLimit: caps.rear_blind_spot ? s.teleop.reverse_budget : null,
        detection: s.detection, labels, font,
      });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [caps, camInfo, main, t]);

  const cls = (cam: typeof front, isMain: boolean) =>
    [styles.cam, isMain ? styles.main : styles.mirror, cam?.role === "back" && styles.flipped].filter(Boolean).join(" ");
  return (
    <>
      {front && <img className={cls(front, main === front)} src={`/stream/${front.id}?${streamKey}`} alt="" />}
      {back && <img className={cls(back, main === back)} src={`/stream/${back.id}?${streamKey}`} alt="" />}
      <canvas ref={canvas} className={styles.overlay} />
      {mirror && <div className={styles.mirrorTag}>{t(mirror.role === "back" ? "cam.rear" : "cam.front")}</div>}
      <div className={styles.vignette} />
      {reversing && back && <div className={styles.reverseBadge}>{t("cam.reversing")}</div>}
    </>
  );
}
