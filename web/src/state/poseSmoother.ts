import type { Pose } from "../api/protocol";
import { settled, springStep, type Spring } from "../ui/spring";

// Odometry below these counts as standing still.
const STILL_V = 0.01, STILL_W = 0.02; // m/s, rad/s
// While still, the estimate has to move this much before the drawing follows (a relocalization, a nudge).
const JUMP_M = 0.05, JUMP_RAD = 0.045;
const MOVING_RESPONSE = 0.15, STILL_RESPONSE = 1.0; // s
const SNAP_M = 1.0; // farther than this (a new map, a reconnect): jump there

const wrap = (a: number) => Math.atan2(Math.sin(a), Math.cos(a));

/**
 * The robot pose to draw. Localization wanders by a centimetre or two and about a degree even when the
 * robot stands still (seen on a Kachaka), and a map that follows the robot shakes with it. While odometry
 * says the robot is still, the drawing stays put unless the estimate moves more than JUMP; while it moves,
 * the drawing follows on short springs, which also smooths the ten updates a second.
 */
export class PoseSmoother {
  private springs: [Spring, Spring, Spring] | null = null;
  private target: Pose = [0, 0, 0];
  private at = 0;
  private out: Pose = [0, 0, 0];

  /** True when the drawing has caught up and nothing is moving. */
  get settled(): boolean {
    const s = this.springs;
    return !s || (settled(s[0], this.target[0]) && settled(s[1], this.target[1]) &&
      settled(s[2], s[2].value + wrap(this.target[2] - s[2].value)));
  }

  /** Advance to `now` (ms) toward the latest estimate and return the pose to draw. */
  step(now: number, raw: Pose, odom: { v: number; w: number } | null | undefined): Pose {
    const s = this.springs;
    if (!s || Math.hypot(raw[0] - this.out[0], raw[1] - this.out[1]) > SNAP_M) {
      this.springs = [{ value: raw[0], velocity: 0 }, { value: raw[1], velocity: 0 }, { value: raw[2], velocity: 0 }];
      this.target = raw;
      this.at = now;
      this.out = [raw[0], raw[1], raw[2]];
      return this.out;
    }
    const still = !!odom && Math.abs(odom.v) < STILL_V && Math.abs(odom.w) < STILL_W;
    const [tx, ty, tth] = this.target;
    if (!still || Math.hypot(raw[0] - tx, raw[1] - ty) > JUMP_M || Math.abs(wrap(raw[2] - tth)) > JUMP_RAD) {
      this.target = raw;
    }
    let dt = Math.min(0.5, Math.max(0, (now - this.at) / 1000));
    this.at = now;
    const response = still ? STILL_RESPONSE : MOVING_RESPONSE;
    let [x, y, th] = s;
    const thTarget = th.value + wrap(this.target[2] - th.value); // turn the short way round
    while (dt > 1e-6) { // small steps, so a canvas drawn ten times a second keeps up too
      const h = Math.min(dt, 1 / 60);
      x = springStep(x, this.target[0], h, response);
      y = springStep(y, this.target[1], h, response);
      th = springStep(th, thTarget, h, response);
      dt -= h;
    }
    this.springs = [x, y, th];
    this.out = [x.value, y.value, wrap(th.value)];
    return this.out;
  }
}

/** One robot per page, drawn by several canvases: they all share this. */
export const robotPose = new PoseSmoother();
