import type { CameraInfo, CameraSpec, Detection, Footprint } from "../../api/protocol";
import { bodyEdges, coverTransform, displayPath, pathPoints, project, stopIndex, type PathPoint, type Px } from "./projection";

const PERSON_TOO_CLOSE = 1.0;
const LANE = 1.0; // m of straight-ahead lane drawn in front of the robot
const REVERSE_LANE = 0.8; // m of lane drawn behind it when reversing
const PATH = 1.2; // m of predicted path
const WARN = 0.3; // m: the red line across the lane
const WALL_H = 0.22; // m: height of the light walls around keep-out zones
const WALL_FADE: [number, number] = [2.2, 4.8]; // m from the camera: walls fade out between these
const STILL_V = 0.01; // m/s: slower than this, turning counts as turning in place

export interface OverlayInput {
  g: CanvasRenderingContext2D;
  W: number;
  H: number;
  dpr: number;
  cam: CameraSpec;
  info: CameraInfo;
  footprint: Footprint;
  reversing: boolean;
  v: number; // smoothed speed (m/s)
  w: number; // smoothed turn rate (rad/s)
  tone: "idle" | "drive" | "blocked";
  zones: Px[][]; // keep-out outlines in base_link, densely sampled
  route: Px[] | null; // planned route in base_link, densely sampled
  pin: Px | null; // pinned destination in base_link
  scan: Px[]; // lidar points in base_link: the guide ends where the robot would be stopped
  hidden: (p: Px) => boolean; // floor points behind an obstacle (see occluder())
  detection: Detection[];
  labels: Record<Detection["label"], string>;
  follow?: { box: [number, number, number, number]; label: string } | null; // the person it follows (front camera)
  cute?: { box: [number, number, number, number]; label: string } | null; // the person cute mode watches
  font: string;
}

/**
 * Windshield overlay, after a car's parking camera: the straight-ahead lane in light blue with a red line
 * 0.3 m out, orange lines for where the body will actually go, keep-out zones as red light walls, the route
 * and pin, detected objects. Nothing is painted on floor the camera cannot see.
 */
export function drawOverlay(o: OverlayInput) {
  const { g, W, H, cam, info, reversing } = o;
  g.clearRect(0, 0, W, H);
  const toScreen = coverTransform(info, W, H, reversing);
  const at = (p: Px, z = 0): Px | null => {
    if (o.hidden(p)) return null;
    const q = project(cam, info, p[0], p[1], z);
    return q && toScreen(q);
  };
  const camDist = (p: Px) => Math.hypot(p[0] - cam.x, p[1] - cam.y);
  g.lineCap = "round";
  g.lineJoin = "round";
  drawWalls(o, at, camDist);
  drawRoute(o, at);
  drawGuide(o, at, camDist);
  drawDetections(o, toScreen);
  if (o.follow && cam.role === "front") drawFollowed(o, o.follow, toScreen, "#e0682a", "rgba(224,104,42,.7)");
  if (o.cute && cam.role === "front") drawFollowed(o, o.cute, toScreen, "#ff6ab4", "rgba(255,106,180,.7)");
}

/** A floor polyline drawn segment by segment, so it can fade with distance and break where it is hidden. */
function stroke(g: CanvasRenderingContext2D, pts: Px[], at: (p: Px) => Px | null, color: string, width: number,
  alpha: (p: Px) => number = () => 1) {
  g.strokeStyle = color;
  g.lineWidth = width;
  g.lineCap = "butt"; // round caps of see-through segments overlap into beads
  let prev: Px | null = null;
  for (const p of pts) {
    const q = at(p);
    if (q && prev) {
      g.globalAlpha = Math.max(0, Math.min(1, alpha(p)));
      if (g.globalAlpha > 0.01) { g.beginPath(); g.moveTo(prev[0], prev[1]); g.lineTo(q[0], q[1]); g.stroke(); }
    }
    prev = q;
  }
  g.globalAlpha = 1;
  g.lineCap = "round";
}

/** A bold line with a darker edge underneath, readable on light and dark floors. */
function boldLine(g: CanvasRenderingContext2D, pts: Px[], at: (p: Px) => Px | null, color: string, width: number,
  alpha: (p: Px) => number = () => 1) {
  stroke(g, pts, at, "rgba(0,0,0,.5)", width * 1.5, alpha);
  stroke(g, pts, at, color, width, alpha);
}

const fade = ([near, far]: [number, number], d: number) => (d <= near ? 1 : d >= far ? 0 : 1 - (d - near) / (far - near));

/** Keep-out zones as translucent red walls standing on their outline, like the invisible walls in a game. */
function drawWalls(o: OverlayInput, at: (p: Px, z?: number) => Px | null, camDist: (p: Px) => number) {
  const { g, dpr } = o;
  for (const outline of o.zones) {
    for (let i = 1; i < outline.length; i++) {
      const a = outline[i - 1]!, b = outline[i]!, f = fade(WALL_FADE, camDist(a));
      if (f <= 0.01) continue;
      const q = [at(a), at(b), at(b, WALL_H), at(a, WALL_H)];
      if (q.some((p) => !p)) continue;
      const [b0, b1, t1, t0] = q as [Px, Px, Px, Px];
      const grad = g.createLinearGradient((b0[0] + b1[0]) / 2, (b0[1] + b1[1]) / 2, (t0[0] + t1[0]) / 2, (t0[1] + t1[1]) / 2);
      grad.addColorStop(0, `rgba(255,59,48,${0.38 * f})`);
      grad.addColorStop(1, "rgba(255,59,48,0)");
      g.fillStyle = grad;
      g.beginPath(); g.moveTo(...b0); g.lineTo(...b1); g.lineTo(...t1); g.lineTo(...t0); g.closePath(); g.fill();
    }
    g.lineWidth = 1.2 * dpr;
    for (const h of [0.08, 0.16]) { // faint scanlines on the wall
      for (let i = 1; i < outline.length; i++) {
        const a = outline[i - 1]!, b = outline[i]!, f = fade(WALL_FADE, camDist(a)) * (1 - h / WALL_H) * 0.55;
        const pa = f > 0.01 ? at(a, h) : null, pb = pa && at(b, h);
        if (!pa || !pb) continue;
        g.strokeStyle = `rgba(255,120,110,${f})`;
        g.beginPath(); g.moveTo(...pa); g.lineTo(...pb); g.stroke();
      }
    }
    g.save();
    g.shadowColor = "rgb(255,80,70)";
    g.shadowBlur = 14 * dpr;
    stroke(g, outline, at, "rgb(255,80,70)", 3 * dpr, (p) => fade(WALL_FADE, camDist(p)));
    g.restore();
  }
}

/** The planned route on the floor, like augmented-reality car navigation, and the pinned destination. */
function drawRoute(o: OverlayInput, at: (p: Px) => Px | null) {
  const { g, dpr } = o;
  if (o.route && o.route.length > 1) stroke(g, o.route, at, "rgba(224,104,42,.42)", 14 * dpr);
  if (o.pin) {
    const ring: Px[] = [];
    for (let i = 0; i <= 32; i++) ring.push([o.pin[0] + 0.15 * Math.cos((i / 32) * 2 * Math.PI), o.pin[1] + 0.15 * Math.sin((i / 32) * 2 * Math.PI)]);
    const pts = ring.map((p) => at(p));
    if (pts.every(Boolean)) {
      g.beginPath();
      (pts as Px[]).forEach(([a, b], i) => (i ? g.lineTo(a, b) : g.moveTo(a, b)));
      g.fillStyle = "rgba(255,69,58,.25)";
      g.fill();
      g.strokeStyle = "#ff453a";
      g.lineWidth = 4 * dpr;
      g.stroke();
    }
  }
}

/**
 * The guide: a light blue lane straight ahead (behind, when reversing) that fades with distance, a red line
 * 0.3 m out, and orange lines for where the body's edges will go at the current speed and turn. Both end where
 * the cockpit would stop the robot. Turning in place gets an arrow.
 */
function drawGuide(o: OverlayInput, at: (p: Px) => Px | null, camDist: (p: Px) => number) {
  const { g, dpr, footprint: fp, reversing } = o;
  if (o.tone !== "idle" && Math.abs(o.v) < STILL_V && Math.abs(o.w) > 0.05) {
    spinArrow(g, Math.sign(o.w), o.W / 2, o.H * 0.64, o.H * 0.085, dpr, o.tone === "blocked"); // above the key panel
    return;
  }
  const laneLen = reversing ? REVERSE_LANE : LANE;
  const straight = pathPoints(reversing ? -0.1 : 0.1, 0, laneLen);
  const lane = straight.slice(0, stopIndex(straight, fp, reversing, o.scan, o.zones));
  const edges = (pts: PathPoint[], side: 0 | 1) => pts.map((p) => bodyEdges(fp, p, reversing)[side]);
  const L = edges(lane, 0), R = edges(lane, 1);
  g.fillStyle = "rgb(10,132,255)";
  for (let i = 1; i < lane.length; i++) {
    const quad = [L[i - 1]!, L[i]!, R[i]!, R[i - 1]!].map((p) => at(p));
    if (quad.some((p) => !p)) continue;
    g.globalAlpha = 0.17 * Math.pow(1 - i / straight.length, 1.2);
    g.beginPath(); (quad as Px[]).forEach(([a, b], k) => (k ? g.lineTo(a, b) : g.moveTo(a, b))); g.closePath(); g.fill();
  }
  g.globalAlpha = 1;
  for (const side of [L, R]) stroke(g, side, at, "rgba(255,255,255,.55)", 2 * dpr, (p) => Math.max(0, 1 - camDist(p) / 1.3));
  const warnAt = Math.round(WARN / 0.02);
  if (warnAt > 0 && warnAt < lane.length) {
    const [l, r] = bodyEdges(fp, lane[warnAt]!, reversing);
    boldLine(g, between(l, r), at, "rgb(255,69,58)", 5 * dpr);
  }
  if (o.tone === "idle") return;
  const all = displayPath(o.v, o.w, reversing ? laneLen : PATH);
  const path = all.slice(0, stopIndex(all, fp, reversing, o.scan, o.zones));
  const color = o.tone === "blocked" ? "rgb(255,69,58)" : "rgb(255,159,10)";
  for (const side of [0, 1] as const) boldLine(g, edges(path, side), at, color, 6 * dpr, (p) => Math.max(0, 1 - camDist(p) / 1.6));
}

/** Points every 2 cm between two floor points, so lens distortion bends the line correctly. */
function between(a: Px, b: Px): Px[] {
  const n = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / 0.02));
  return Array.from({ length: n + 1 }, (_, k): Px => [a[0] + ((b[0] - a[0]) * k) / n, a[1] + ((b[1] - a[1]) * k) / n]);
}

/** A curved arrow low in the view: turning in place has no path on the floor to show. dir < 0 turns right. */
function spinArrow(g: CanvasRenderingContext2D, dir: number, cx: number, cy: number, r: number, dpr: number, blocked: boolean) {
  const color = blocked ? "rgb(255,69,58)" : "rgb(255,159,10)";
  const cw = dir < 0, a0 = Math.PI * 1.05, a1 = Math.PI * 1.95, to = cw ? a1 : a0;
  g.save();
  g.lineCap = "round";
  g.strokeStyle = "rgba(0,0,0,.35)";
  g.lineWidth = 15 * dpr;
  g.beginPath(); g.arc(cx, cy, r, a0, a1); g.stroke();
  g.strokeStyle = color;
  g.lineWidth = 10 * dpr;
  g.shadowColor = color;
  g.shadowBlur = 10 * dpr;
  g.beginPath(); g.arc(cx, cy, r, a0, a1); g.stroke();
  const ex = cx + r * Math.cos(to), ey = cy + r * Math.sin(to), t = to + (cw ? Math.PI / 2 : -Math.PI / 2);
  g.fillStyle = color;
  g.beginPath();
  g.moveTo(ex + 19 * dpr * Math.cos(t), ey + 19 * dpr * Math.sin(t));
  g.lineTo(ex + 14 * dpr * Math.cos(t + 2.2), ey + 14 * dpr * Math.sin(t + 2.2));
  g.lineTo(ex + 14 * dpr * Math.cos(t - 2.2), ey + 14 * dpr * Math.sin(t - 2.2));
  g.closePath(); g.fill();
  g.restore();
}

/** The person it follows (blue) or cute mode watches (pink): a thicker frame with a tag, over the detector's box. */
function drawFollowed(o: OverlayInput, f: { box: [number, number, number, number]; label: string }, toScreen: (p: Px) => Px,
  color: string, glow: string) {
  const { g, dpr } = o;
  const [x, y, w, h] = f.box;
  const [x1, y1] = toScreen([x, y]), [x2, y2] = toScreen([x + w, y + h]);
  const left = Math.min(x1, x2), top = Math.min(y1, y2);
  g.save();
  g.strokeStyle = color;
  g.lineWidth = 5 * dpr;
  g.shadowColor = glow;
  g.shadowBlur = 12 * dpr;
  g.beginPath(); g.roundRect(left - 3 * dpr, top - 3 * dpr, Math.abs(x2 - x1) + 6 * dpr, Math.abs(y2 - y1) + 6 * dpr, 10 * dpr); g.stroke();
  g.restore();
  g.font = `700 ${14 * dpr}px ${o.font}`;
  const tw = g.measureText(f.label).width + 16 * dpr, ty = Math.min(top + Math.abs(y2 - y1) + 8 * dpr, g.canvas.height - 28 * dpr);
  g.fillStyle = color;
  g.beginPath(); g.roundRect(left, ty, tw, 24 * dpr, 7 * dpr); g.fill();
  g.fillStyle = "#fff";
  g.fillText(f.label, left + 8 * dpr, ty + 17 * dpr);
}

function drawDetections(o: OverlayInput, toScreen: (p: Px) => Px) {
  const { g, dpr, cam } = o;
  g.font = `600 ${14 * dpr}px ${o.font}`;
  for (const d of o.detection) {
    if (d.camera !== cam.id) continue;
    const [x1, y1] = toScreen([d.x, d.y]), [x2, y2] = toScreen([d.x + d.w, d.y + d.h]);
    const person = d.label === "person", close = person && d.dist > 0 && d.dist < PERSON_TOO_CLOSE;
    const color = close ? "#ff453a" : person ? "#30d158" : "rgba(255,255,255,.8)";
    const left = Math.min(x1, x2), top = Math.min(y1, y2);
    g.strokeStyle = color;
    g.lineWidth = 3 * dpr;
    g.beginPath(); g.roundRect(left, top, Math.abs(x2 - x1), Math.abs(y2 - y1), 8 * dpr); g.stroke();
    const label = `${o.labels[d.label]}${d.dist > 0 ? ` ${d.dist.toFixed(1)} m` : ""}`;
    const tw = g.measureText(label).width + 14 * dpr;
    g.fillStyle = color;
    g.beginPath(); g.roundRect(left, top - 24 * dpr, tw, 22 * dpr, 6 * dpr); g.fill();
    g.fillStyle = "#000";
    g.fillText(label, left + 7 * dpr, top - 8 * dpr);
  }
}
