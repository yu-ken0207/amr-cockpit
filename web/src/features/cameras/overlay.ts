import type { CameraInfo, CameraSpec, Detection, Footprint } from "../../api/protocol";
import { bodyEdges, coverTransform, drawnLength, pathPoints, project, shownSpeed, type Px } from "./projection";

const PERSON_TOO_CLOSE = 1.0;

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
  hidden: (p: Px) => boolean; // floor points behind an obstacle (see occluder())
  reverseLimit: number | null; // meters that may be reversed, when the rear is blind
  detection: Detection[];
  labels: Record<Detection["label"], string>;
  font: string;
}

/** Windshield overlay: the path the body edges will sweep, distance marks, detected objects. Nothing is
 *  painted on floor the camera cannot see. */
export function drawOverlay(o: OverlayInput) {
  const { g, W, H, dpr, cam, info, footprint, reversing } = o;
  g.clearRect(0, 0, W, H);
  const toScreen = coverTransform(info, W, H, reversing);
  const toPx = (p: Px) => {
    const q = o.hidden(p) ? null : project(cam, info, p[0], p[1]);
    return q && toScreen(q);
  };
  const speed = shownSpeed(o.v, reversing);
  const base = reversing ? Math.max(0.1, Math.min(0.4, (o.reverseLimit ?? 0.4) + 0.05)) : 1.2;
  const dist = drawnLength(speed, o.w, base);
  const pts = pathPoints(speed, o.w, dist);

  g.lineCap = "round";
  g.lineJoin = "round";
  // Keep-out zones painted on the floor, like road markings
  g.strokeStyle = "rgba(255,69,58,.9)";
  g.lineWidth = 4 * dpr;
  for (const outline of o.zones) {
    g.beginPath();
    let drawing = false;
    for (const p of outline) {
      const q = toPx(p);
      if (!q) { drawing = false; continue; }
      if (drawing) g.lineTo(q[0], q[1]); else g.moveTo(q[0], q[1]);
      drawing = true;
    }
    g.stroke();
  }

  // The planned route on the floor, like augmented-reality car navigation
  if (o.route && o.route.length > 1) {
    g.strokeStyle = "rgba(10,132,255,.42)";
    g.lineWidth = 14 * dpr;
    g.beginPath();
    let drawing = false;
    for (const p of o.route) {
      const q = toPx(p);
      if (!q) { drawing = false; continue; }
      if (drawing) g.lineTo(q[0], q[1]); else g.moveTo(q[0], q[1]);
      drawing = true;
    }
    g.stroke();
  }
  if (o.pin) {
    const ring: Px[] = [];
    for (let i = 0; i <= 32; i++) ring.push([o.pin[0] + 0.15 * Math.cos((i / 32) * 2 * Math.PI), o.pin[1] + 0.15 * Math.sin((i / 32) * 2 * Math.PI)]);
    const pts = ring.map(toPx);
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

  const moving = o.tone !== "idle";
  const lineColor = o.tone === "blocked" ? "rgba(255,69,58,.95)" : !moving ? "rgba(255,255,255,.4)"
    : reversing ? "rgba(255,214,10,.9)" : "rgba(10,132,255,.95)";
  for (const side of [0, 1] as const) {
    const line = pts.map((p) => toPx(bodyEdges(footprint, p, reversing)[side])).filter((p): p is Px => !!p);
    if (line.length < 2) continue;
    g.strokeStyle = lineColor;
    g.lineWidth = 5 * dpr;
    g.setLineDash(moving ? [] : [14 * dpr, 12 * dpr]);
    g.beginPath();
    line.forEach(([a, b], i) => (i ? g.lineTo(a, b) : g.moveTo(a, b)));
    g.stroke();
  }
  g.setLineDash([]);

  const marks: [number, string][] = reversing
    ? [[0.1, "#ff453a"], [0.2, "#ffd60a"], [0.3, "#30d158"]]
    : [[0.3, "#ff453a"], [0.6, "#ffd60a"], [1.0, "#30d158"]];
  for (const [d, color] of marks) {
    if (d > dist) continue;
    const p = pts[Math.min(pts.length - 1, Math.round(d / 0.02))];
    if (!p) continue;
    const [l, r] = bodyEdges(footprint, p, reversing).map(toPx);
    if (!l || !r) continue;
    g.strokeStyle = color;
    g.globalAlpha = moving ? 0.85 : 0.4;
    g.lineWidth = 4 * dpr;
    g.beginPath(); g.moveTo(...l); g.lineTo(...r); g.stroke();
    g.globalAlpha = 1;
  }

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
