import type { KeepOut, Location, MapInfo, Pose, Rect, Shelf, Vec2, Zone } from "../../api/protocol";
import type { MapView } from "./mapView";
import { headingTip } from "./places";
import type { Route } from "./mapState";
import { grips, sizeText } from "./zoneEdit";

/** A patrol stop on the map: a numbered disc, optionally with the heading it faces. */
export interface PaintStop {
  x: number;
  y: number;
  text: string; // number or ✓ / ✕
  color: string;
  yaw?: number | null;
  selected?: boolean;
  label?: string;
  /** A turn on the spot that only sweeps part of the way round: from, to (rad, map frame, counter-clockwise). */
  sweep?: [number, number] | null;
  /** Where its checks face for their photos (rad, map frame): dashed rays, a metre and a half long. */
  aims?: number[];
}

/** A stretch of a patrol route: planned (blue), the way home (grey, dashed), or driven (blue, thin); or a capture
 * plan's leg: photographing (blue), not (grey), through a zone or a wall (red), each with arrows the way it is
 * driven, and the robot's own way between two of them (grey, dotted); or a line being drawn (orange, dashed). */
export interface PaintLeg {
  points: Vec2[];
  kind: "route" | "home" | "driven" | "leg" | "legOff" | "legBad" | "draft" | "jump";
  selected?: boolean;
}

const ROBOT = "#e0682a"; // the robot, its way, and the places it goes to
const LEG_COLOR = { leg: "#3aa0d8", legOff: "rgba(142,142,147,.95)", legBad: "#ff453a" } as const;
const ARROW_EVERY_M = 1.2;

/** Small arrows along a line, the way it goes. */
function arrows(g: CanvasRenderingContext2D, v: MapView, pts: Vec2[], dpr: number) {
  const every = Math.max(ARROW_EVERY_M, (40 * dpr) / v.ppm), s = 4 * dpr;
  let next = every / 2;
  let run = 0;
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = pts[i - 1]!, [bx, by] = pts[i]!;
    const seg = Math.hypot(bx - ax, by - ay);
    while (seg > 0 && next <= run + seg) {
      const f = (next - run) / seg;
      const [cx, cy] = v.toCanvas(ax + (bx - ax) * f, ay + (by - ay) * f);
      const [dx, dy] = v.toCanvas(bx, by);
      const [ex, ey] = v.toCanvas(ax, ay);
      const ang = Math.atan2(dy - ey, dx - ex);
      g.beginPath();
      g.moveTo(cx - s * Math.cos(ang - 0.6), cy - s * Math.sin(ang - 0.6));
      g.lineTo(cx + s * 0.6 * Math.cos(ang), cy + s * 0.6 * Math.sin(ang));
      g.lineTo(cx - s * Math.cos(ang + 0.6), cy - s * Math.sin(ang + 0.6));
      g.stroke();
      next += every;
    }
    run += seg;
  }
}

export const HEADING_PX = 26; // the heading arrow's tip, from the stop's centre (CSS pixels)

/** A run's coverage: what the lidar saw near the path, and which of it the cameras photographed. */
export interface PaintCover {
  weak?: Set<string>; // "i,j": seen, but not well enough (orange)
  cell: number; // m; cell (i, j) holds x from i * cell to (i + 1) * cell
  target: [number, number][];
  covered: Set<string>; // "i,j"
}

/** A look point: where runs stop and turn to photograph what the way misses. */
export interface PaintLook {
  x: number;
  y: number;
  yaws: number[]; // where the front camera faces; with `back`, the back camera faces the other way at the same time
  back?: boolean;
}

export interface MapLayers {
  map: MapInfo;
  image: HTMLImageElement;
  zones: KeepOut[];
  draft?: Rect | null;
  area?: Rect | null; // a capture plan's area: green, dashed
  box?: Rect | null; // a rectangle being drawn to sweep back and forth: orange, dashed
  vertices?: Vec2[]; // the selected leg's points, to drag: small squares...
  vertex?: number | null; // ...this one selected
  selected?: Zone | null; // the zone being edited: drawn with its grips and its size
  trail: Vec2[];
  route: Route | null;
  legs?: PaintLeg[];
  stops?: PaintStop[];
  cover?: PaintCover | null;
  looks?: PaintLook[];
  quietZones?: boolean; // keep-out zones in grey: under a coverage layer, red means missed
  recordOnly?: Zone[]; // record-only areas: blue, dashed
  recordDraft?: Rect | null;
  priority?: { zone: Rect; label: string }[]; // the sentry's priority areas: amber, dotted, named
  priorityDraft?: Rect | null;
  sentryPoints?: Vec2[]; // where the sentry turns round: small amber dots
  sentryRange?: { zone: Rect; label: string; strong: boolean } | null; // where the sentry walks: teal
  overlay?: Vec2[]; // points to check against the map, in red: an old map's walls where an alignment puts them
  locations: Location[];
  place?: string | null; // the one tapped: ringed
  turning?: boolean; // it is being changed: with its arrow, which turns it
  placesLeft?: { at: Vec2; to: Vec2; label: string }[]; // saved places to drag in the robot's app: from where, to where
  shelves: Shelf[];
  carrying?: string | null; // a shelf on board rides with the robot: not drawn where it stood
  pin: Vec2 | null;
  person?: Vec2 | null; // the person it follows
  found?: Vec2[]; // where a search found what it looks for
  marks?: { at: Vec2; color: string }[]; // where the guard saw somebody (perhaps): coloured dots
  pose: Pose | null;
  twin?: { pose: Pose | null; trail: Vec2[] } | null; // a dry run: the twin's way and where it is (dry_run.py)
  labels: boolean;
  dpr: number;
  font: string;
  homeLabel: string;
}

function polyline(g: CanvasRenderingContext2D, v: MapView, pts: Vec2[]) {
  g.beginPath();
  pts.forEach(([x, y], i) => { const [a, b] = v.toCanvas(x, y); if (i) g.lineTo(a, b); else g.moveTo(a, b); });
}

/** A selected zone: a firmer outline, a grip on each corner and edge, and its size above it. */
function paintSelected(g: CanvasRenderingContext2D, v: MapView, z: Zone, dpr: number, font: string) {
  polyline(g, v, [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]]);
  g.closePath();
  g.strokeStyle = "#ff453a";
  g.lineWidth = 3 * dpr;
  g.stroke();
  const s = 10 * dpr;
  for (const [, [x, y]] of grips(z)) {
    const [cx, cy] = v.toCanvas(x, y);
    g.fillStyle = "#fff";
    g.strokeStyle = "#ff453a";
    g.lineWidth = 2 * dpr;
    g.beginPath();
    g.roundRect(cx - s / 2, cy - s / 2, s, s, 2 * dpr);
    g.fill();
    g.stroke();
  }
  // the size, centred above the zone's topmost point on screen
  const corners = grips(z).slice(0, 4).map(([, [x, y]]) => v.toCanvas(x, y));
  const top = Math.min(...corners.map(([, y]) => y));
  const mid = corners.reduce((a, [x]) => a + x, 0) / corners.length;
  const text = sizeText(z);
  g.font = `600 ${14 * dpr}px ${font}`;
  const w = g.measureText(text).width + 14 * dpr, h = 20 * dpr, y = Math.max(top - 14 * dpr - h, 4 * dpr);
  g.fillStyle = "rgba(29,29,31,.86)";
  g.beginPath();
  g.roundRect(mid - w / 2, y, w, h, h / 2);
  g.fill();
  g.fillStyle = "#fff";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText(text, mid, y + h / 2 + 0.5 * dpr);
  g.textAlign = "start";
  g.textBaseline = "alphabetic";
}

/** A saved place: a map pin with its point on it. */
function placePin(g: CanvasRenderingContext2D, x: number, y: number, dpr: number, color: string) {
  const r = 6.5 * dpr, cy = y - 13 * dpr;
  g.fillStyle = color;
  g.beginPath(); g.arc(x, cy, r, Math.PI * 0.85, Math.PI * 0.15); g.lineTo(x, y); g.closePath(); g.fill();
  g.fillStyle = "#fff";
  g.beginPath(); g.arc(x, cy, 2.4 * dpr, 0, Math.PI * 2); g.fill();
}

export function paintMap(g: CanvasRenderingContext2D, v: MapView, L: MapLayers) {
  const { map, dpr } = L;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.fillStyle = "#f3ebe0";
  g.fillRect(0, 0, g.canvas.width, g.canvas.height);
  g.imageSmoothingEnabled = false;
  g.setTransform(...v.imageTransform(map));
  g.drawImage(L.image, 0, 0);
  g.setTransform(1, 0, 0, 1, 0, 0);

  for (const z of L.draft ? [...L.zones, L.draft] : L.zones) {
    const night = "after_hours" in z && z.after_hours; // a keep-out zone held only after hours: lighter, dashed
    polyline(g, v, [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]]);
    g.closePath();
    g.fillStyle = L.quietZones ? "rgba(142,142,147,.14)" : night ? "rgba(255,69,58,.10)" : "rgba(255,69,58,.22)";
    g.strokeStyle = L.quietZones ? "rgba(99,99,102,.8)" : "rgba(255,69,58,.9)";
    g.lineWidth = (L.quietZones ? 1.5 : 2) * dpr;
    if (L.quietZones || night) g.setLineDash([6 * dpr, 4 * dpr]);
    g.fill();
    g.stroke();
    g.setLineDash([]);
  }
  for (const z of L.recordDraft ? [...(L.recordOnly ?? []), L.recordDraft] : L.recordOnly ?? []) {
    polyline(g, v, [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]]);
    g.closePath();
    g.fillStyle = "rgba(58,160,216,.12)";
    g.strokeStyle = "rgba(58,160,216,.9)";
    g.lineWidth = 2 * dpr;
    g.setLineDash([7 * dpr, 4 * dpr]);
    g.fill();
    g.stroke();
    g.setLineDash([]);
  }
  const drafted = L.priorityDraft ? [{ zone: L.priorityDraft, label: "" }] : [];
  for (const { zone: z, label: name } of [...(L.priority ?? []), ...drafted]) {
    const corners: Vec2[] = [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]];
    polyline(g, v, corners);
    g.closePath();
    g.fillStyle = "rgba(255,159,10,.12)";
    g.strokeStyle = "rgba(255,159,10,.95)";
    g.lineWidth = 2 * dpr;
    g.setLineDash([2 * dpr, 4 * dpr]);
    g.fill();
    g.stroke();
    g.setLineDash([]);
    if (name) { // in the corner nearest the canvas's top left, whichever way the map is turned
      const at = corners.map(([x, y]) => v.toCanvas(x, y)).reduce((a, b) => (b[0] + b[1] < a[0] + a[1] ? b : a));
      g.font = `600 ${13 * dpr}px ${L.font}`;
      g.fillStyle = "#ff9f0a";
      g.fillText(name, at[0] + 5 * dpr, at[1] + 15 * dpr);
    }
  }
  if (L.sentryRange) {
    const { zone: z, label: name, strong } = L.sentryRange;
    const corners: Vec2[] = [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]];
    polyline(g, v, corners);
    g.closePath();
    g.strokeStyle = strong ? "rgba(100,210,255,.95)" : "rgba(100,210,255,.5)";
    g.lineWidth = (strong ? 2.5 : 1.5) * dpr;
    g.setLineDash([10 * dpr, 6 * dpr]);
    if (strong) { g.fillStyle = "rgba(100,210,255,.06)"; g.fill(); }
    g.stroke();
    g.setLineDash([]);
    if (strong && name) {
      const at = corners.map(([x, y]) => v.toCanvas(x, y)).reduce((a, b) => (b[0] + b[1] < a[0] + a[1] ? b : a));
      g.font = `600 ${13 * dpr}px ${L.font}`;
      g.fillStyle = "#64d2ff";
      g.fillText(name, at[0] + 5 * dpr, at[1] + 15 * dpr);
    }
  }
  for (const [px, py] of L.sentryPoints ?? []) {
    const [x, y] = v.toCanvas(px, py);
    g.fillStyle = "rgba(255,159,10,.85)";
    g.beginPath(); g.arc(x, y, 3 * dpr, 0, Math.PI * 2); g.fill();
  }
  if (L.selected) paintSelected(g, v, L.selected, dpr, L.font);
  if (L.box) {
    const a = L.box;
    polyline(g, v, [[a.x1, a.y1], [a.x2, a.y1], [a.x2, a.y2], [a.x1, a.y2]]);
    g.closePath();
    g.fillStyle = "rgba(255,159,10,.08)";
    g.strokeStyle = "#ff9f0a";
    g.lineWidth = 2 * dpr;
    g.setLineDash([6 * dpr, 5 * dpr]);
    g.fill();
    g.stroke();
    g.setLineDash([]);
  }

  if (L.area) {
    const a = L.area;
    polyline(g, v, [[a.x1, a.y1], [a.x2, a.y1], [a.x2, a.y2], [a.x1, a.y2]]);
    g.closePath();
    g.fillStyle = "rgba(48,209,88,.07)";
    g.strokeStyle = "rgba(48,209,88,.95)";
    g.lineWidth = 2 * dpr;
    g.setLineDash([8 * dpr, 5 * dpr]);
    g.fill();
    g.stroke();
    g.setLineDash([]);
  }

  if (L.cover) {
    const c = L.cover, side = Math.max(2 * dpr, c.cell * v.ppm);
    for (const [i, j] of c.target) {
      const [x, y] = v.toCanvas((i + 0.5) * c.cell, (j + 0.5) * c.cell);
      const k = `${i},${j}`;
      g.fillStyle = c.covered.has(k) ? "rgba(48,209,88,.9)" : c.weak?.has(k) ? "rgba(255,159,10,.9)" : "rgba(255,69,58,.95)";
      g.fillRect(x - side / 2, y - side / 2, side, side);
    }
  }

  if (L.overlay?.length) {
    g.fillStyle = "rgba(255,45,85,.85)";
    const r = Math.max(1.5 * dpr, 0.03 * v.ppm);
    for (const [x, y] of L.overlay) {
      const [a, b] = v.toCanvas(x, y);
      g.fillRect(a - r, b - r, 2 * r, 2 * r);
    }
  }

  if (L.trail.length > 1) {
    g.strokeStyle = "rgba(224,104,42,.4)";
    g.lineWidth = 3 * dpr;
    g.lineJoin = "round";
    polyline(g, v, L.trail);
    g.stroke();
  }

  if (L.route && L.route.points.length > 1) {
    g.lineJoin = "round";
    g.lineCap = "round";
    g.strokeStyle = "#fff";
    g.lineWidth = 9 * dpr;
    polyline(g, v, L.route.points);
    g.stroke();
    g.strokeStyle = ROBOT;
    g.lineWidth = 5 * dpr;
    g.setLineDash([0.1, 10 * dpr]); // round dots
    polyline(g, v, L.route.points);
    g.stroke();
    g.setLineDash([]);
  }

  for (const leg of L.legs ?? []) {
    if (leg.points.length < 2) continue;
    g.lineJoin = "round";
    g.lineCap = "round";
    if (leg.kind === "jump") {
      g.setLineDash([2 * dpr, 5 * dpr]);
      g.strokeStyle = "rgba(142,142,147,.95)";
      g.lineWidth = 2.5 * dpr;
      polyline(g, v, leg.points);
      g.stroke();
      g.setLineDash([]);
      continue;
    }
    if (leg.kind === "home" || leg.kind === "draft") {
      g.setLineDash([8 * dpr, 7 * dpr]);
      g.strokeStyle = leg.kind === "draft" ? "#ff9f0a" : "rgba(142,142,147,.95)";
      g.lineWidth = 3.5 * dpr;
      polyline(g, v, leg.points);
      g.stroke();
      g.setLineDash([]);
      continue;
    }
    if (leg.kind === "leg" || leg.kind === "legOff" || leg.kind === "legBad") {
      g.strokeStyle = leg.selected ? "#ff9f0a" : "#fff";
      g.lineWidth = (leg.selected ? 11 : 8) * dpr;
      polyline(g, v, leg.points);
      g.stroke();
      g.strokeStyle = LEG_COLOR[leg.kind];
      g.lineWidth = 4.5 * dpr;
      polyline(g, v, leg.points);
      g.stroke();
      g.strokeStyle = "#fff";
      g.lineWidth = 1.6 * dpr;
      arrows(g, v, leg.points, dpr);
      continue;
    }
    const wide = leg.kind === "route";
    g.strokeStyle = "#fff";
    g.lineWidth = (wide ? 8 : 6) * dpr;
    polyline(g, v, leg.points);
    g.stroke();
    g.strokeStyle = wide ? "#3aa0d8" : "rgba(58,160,216,.85)";
    g.lineWidth = (wide ? 4.5 : 3) * dpr;
    polyline(g, v, leg.points);
    g.stroke();
  }

  (L.vertices ?? []).forEach(([x, y], i) => {
    const [cx, cy] = v.toCanvas(x, y), s = (i === L.vertex ? 6 : 4.5) * dpr;
    g.fillStyle = i === L.vertex ? "#ff9f0a" : "#fff";
    g.strokeStyle = "#3aa0d8";
    g.lineWidth = 1.8 * dpr;
    g.fillRect(cx - s, cy - s, 2 * s, 2 * s);
    g.strokeRect(cx - s, cy - s, 2 * s, 2 * s);
  });

  for (const lk of L.looks ?? []) {
    const [x, y] = v.toCanvas(lk.x, lk.y), r = 6 * dpr;
    g.strokeStyle = "#bf5af2";
    g.lineWidth = 2.5 * dpr;
    g.lineCap = "round";
    for (const yaw of lk.yaws) { // a short line each way the cameras look from here; the back camera's fainter
      const [ax, ay] = v.toCanvas(lk.x + Math.cos(yaw), lk.y + Math.sin(yaw));
      const a = Math.atan2(ay - y, ax - x);
      g.strokeStyle = "#bf5af2";
      g.beginPath(); g.moveTo(x, y); g.lineTo(x + Math.cos(a) * 18 * dpr, y + Math.sin(a) * 18 * dpr); g.stroke();
      if (lk.back) {
        g.strokeStyle = "rgba(191,90,242,.45)";
        g.beginPath(); g.moveTo(x, y); g.lineTo(x - Math.cos(a) * 14 * dpr, y - Math.sin(a) * 14 * dpr); g.stroke();
      }
    }
    g.fillStyle = "#bf5af2"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); g.stroke();
  }

  g.font = `600 ${13 * dpr}px ${L.font}`;
  const taken: [number, number, number, number][] = [];
  const label = (text: string, x: number, y: number) => {
    if (!L.labels) return;
    const w = g.measureText(text).width, h = 14 * dpr;
    const tx = x + 7 * dpr + w > g.canvas.width ? x - 11 * dpr - w : x + 7 * dpr; // on the left at the right edge
    const free = (ty: number) => taken.every(([a, b, c, d]) => tx + w < a || tx > c || ty < b || ty - h > d);
    const ty = [y - 6 * dpr, y + 9 * dpr, y - 21 * dpr].find(free);
    if (ty === undefined) return;
    taken.push([tx, ty - h, tx + w, ty]);
    g.lineWidth = 3 * dpr;
    g.strokeStyle = "rgba(255,255,255,.9)";
    g.strokeText(text, tx, ty);
    g.fillStyle = "#1d1d1f";
    g.fillText(text, tx, ty);
  };
  for (const l of L.locations) {
    const [x, y] = v.toCanvas(l.x, l.y);
    if (l.id === L.place) {
      g.strokeStyle = ROBOT; g.lineWidth = 3 * dpr;
      g.beginPath(); g.arc(x, y - 9 * dpr, 17 * dpr, 0, Math.PI * 2); g.stroke();
    }
    placePin(g, x, y, dpr, l.id === "home" ? "#1f9d47" : ROBOT);
    label(l.id === "home" ? L.homeLabel : l.name, x + 3 * dpr, y - 3 * dpr);
  }
  for (const p of L.placesLeft ?? []) {
    const [ax, ay] = v.toCanvas(...p.at), [x, y] = v.toCanvas(...p.to);
    g.setLineDash([4 * dpr, 3 * dpr]);
    g.strokeStyle = "#e8890c";
    g.lineWidth = 1.5 * dpr;
    g.beginPath(); g.moveTo(ax, ay); g.lineTo(x, y); g.stroke();
    g.lineWidth = 2 * dpr;
    g.beginPath(); g.arc(x, y, 7 * dpr, 0, Math.PI * 2); g.stroke();
    g.setLineDash([]);
    label(p.label, x, y);
  }
  for (const s of L.shelves.filter((s) => s.id !== L.carrying)) {
    const [x, y] = v.toCanvas(s.x, s.y), r = 5 * dpr;
    g.fillStyle = "#8e5cf7";
    g.fillRect(x - r, y - r, 2 * r, 2 * r);
    label(s.name, x, y);
  }
  const turned = L.turning && L.locations.find((l) => l.id === L.place);
  if (turned) { // over the names, which would hide it
    const l = turned, [x, y] = v.toCanvas(l.x, l.y);
    g.strokeStyle = ROBOT; g.lineWidth = 3 * dpr;
    const [tx, ty] = headingTip(v, l, dpr), a = Math.atan2(ty - y + 9 * dpr, tx - x);
    g.fillStyle = ROBOT;
    g.beginPath(); g.moveTo(x + Math.cos(a) * 17 * dpr, y - 9 * dpr + Math.sin(a) * 17 * dpr); g.lineTo(tx, ty); g.stroke();
    g.beginPath(); g.moveTo(tx + Math.cos(a) * 9 * dpr, ty + Math.sin(a) * 9 * dpr);
    for (const b of [a + 2.4, a - 2.4]) g.lineTo(tx + Math.cos(b) * 11 * dpr, ty + Math.sin(b) * 11 * dpr);
    g.closePath(); g.fill();
  }

  for (const st of L.stops ?? []) {
    const [x, y] = v.toCanvas(st.x, st.y), r = 10 * dpr;
    if (st.selected) {
      g.fillStyle = "rgba(58,160,216,.22)";
      g.beginPath(); g.arc(x, y, r * 1.9, 0, Math.PI * 2); g.fill();
    }
    if (st.sweep) { // the part of the way round it turns; the canvas's y points down, so angles run the other way
      const [from, to] = st.sweep;
      const span = ((to - from) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI);
      g.fillStyle = "rgba(255,159,10,.28)";
      g.strokeStyle = "rgba(255,159,10,.9)";
      g.lineWidth = 1.5 * dpr;
      g.beginPath(); g.moveTo(x, y); g.arc(x, y, r * 2.6, -from, -from - span, true); g.closePath();
      g.fill(); g.stroke();
    }
    for (const aim of st.aims ?? []) {
      const [ax, ay] = v.toCanvas(st.x + 1.5 * Math.cos(aim), st.y + 1.5 * Math.sin(aim));
      g.setLineDash([5 * dpr, 4 * dpr]);
      g.strokeStyle = "rgba(191,90,242,.95)";
      g.lineWidth = 2 * dpr;
      g.beginPath(); g.moveTo(x, y); g.lineTo(ax, ay); g.stroke();
      g.setLineDash([]);
      g.fillStyle = "rgba(191,90,242,.95)";
      g.beginPath(); g.arc(ax, ay, 3.5 * dpr, 0, Math.PI * 2); g.fill();
    }
    if (st.yaw != null) {
      const [ax, ay] = v.toCanvas(st.x + Math.cos(st.yaw), st.y + Math.sin(st.yaw));
      const a = Math.atan2(ay - y, ax - x), tip = HEADING_PX * dpr;
      g.save();
      g.translate(x, y);
      g.rotate(a);
      g.fillStyle = st.color; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
      g.beginPath(); g.moveTo(tip, 0); g.lineTo(r + 2 * dpr, -6 * dpr); g.lineTo(r + 2 * dpr, 6 * dpr); g.closePath();
      g.fill(); g.stroke();
      g.restore();
    }
    g.fillStyle = st.color; g.strokeStyle = "#fff"; g.lineWidth = 2.5 * dpr;
    g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); g.stroke();
    g.fillStyle = "#fff";
    g.textAlign = "center"; g.textBaseline = "middle";
    g.font = `700 ${13 * dpr}px ${L.font}`;
    g.fillText(st.text, x, y + 0.5 * dpr);
    g.textAlign = "start"; g.textBaseline = "alphabetic";
    g.font = `600 ${13 * dpr}px ${L.font}`;
    if (st.label) label(st.label, x + 8 * dpr, y + 4 * dpr);
  }

  for (const f of L.found ?? []) {
    const [x, y] = v.toCanvas(f[0], f[1]);
    g.fillStyle = "rgba(48,209,88,.25)";
    g.beginPath(); g.arc(x, y, 12 * dpr, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#30d158"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.arc(x, y, 5 * dpr, 0, Math.PI * 2); g.fill(); g.stroke();
  }
  for (const m of L.marks ?? []) {
    const [x, y] = v.toCanvas(m.at[0], m.at[1]);
    g.fillStyle = m.color; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.arc(x, y, 5 * dpr, 0, Math.PI * 2); g.fill(); g.stroke();
  }
  if (L.person) {
    const [x, y] = v.toCanvas(L.person[0], L.person[1]);
    g.fillStyle = "rgba(58,160,216,.22)";
    g.beginPath(); g.arc(x, y, 14 * dpr, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#3aa0d8";
    g.strokeStyle = "#fff";
    g.lineWidth = 2 * dpr;
    g.beginPath(); g.arc(x, y, 6 * dpr, 0, Math.PI * 2); g.fill(); g.stroke();
  }
  if (L.pin) {
    const [x, y] = v.toCanvas(L.pin[0], L.pin[1]);
    g.fillStyle = "#ff453a"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.moveTo(x, y); g.lineTo(x, y - 9 * dpr); g.stroke();
    g.beginPath(); g.arc(x, y - 15 * dpr, 7 * dpr, 0, Math.PI * 2); g.fill(); g.stroke();
  }

  if (L.twin) { // the twin's way, then the twin, in purple: under the real robot
    if (L.twin.trail.length > 1) {
      g.setLineDash([6 * dpr, 4 * dpr]);
      g.strokeStyle = "rgba(142,92,247,.85)";
      g.lineWidth = 2.5 * dpr;
      polyline(g, v, L.twin.trail);
      g.stroke();
      g.setLineDash([]);
    }
    if (L.twin.pose) {
      const [tx, ty, tyaw] = L.twin.pose;
      const [x, y] = v.toCanvas(tx, ty), [ax, ay] = v.toCanvas(tx + Math.cos(tyaw), ty + Math.sin(tyaw));
      const r = 7 * dpr;
      g.save();
      g.translate(x, y);
      g.rotate(Math.atan2(ay - y, ax - x));
      g.globalAlpha = 0.8;
      g.fillStyle = "#8e5cf7"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
      g.beginPath(); g.moveTo(r * 1.5, 0); g.lineTo(-r, -r); g.lineTo(-r * 0.4, 0); g.lineTo(-r, r); g.closePath();
      g.fill(); g.stroke();
      g.restore();
    }
  }
  if (L.pose) {
    const [px, py, yaw] = L.pose;
    const [x, y] = v.toCanvas(px, py);
    const [ax, ay] = v.toCanvas(px + Math.cos(yaw), py + Math.sin(yaw));
    const r = 7 * dpr;
    g.fillStyle = "rgba(224,104,42,.2)";
    g.beginPath(); g.arc(x, y, r * 2.6, 0, Math.PI * 2); g.fill();
    g.save();
    g.translate(x, y);
    g.rotate(Math.atan2(ay - y, ax - x));
    g.fillStyle = ROBOT; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.moveTo(r * 1.5, 0); g.lineTo(-r, -r); g.lineTo(-r * 0.4, 0); g.lineTo(-r, r); g.closePath();
    g.fill(); g.stroke();
    g.restore();
  }
}

/** Keep the canvas backing store in step with its CSS size and the screen's pixel ratio. */
export function fitCanvas(c: HTMLCanvasElement): number {
  const r = c.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  const w = Math.round(r.width * dpr), h = Math.round(r.height * dpr);
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  return dpr;
}
