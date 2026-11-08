import type { Location, MapInfo, Pose, Shelf, Vec2, Zone } from "../../api/protocol";
import type { MapView } from "./mapView";
import type { Route } from "./mapState";

export interface MapLayers {
  map: MapInfo;
  image: HTMLImageElement;
  zones: Zone[];
  draft?: Omit<Zone, "id"> | null;
  trail: Vec2[];
  route: Route | null;
  locations: Location[];
  shelves: Shelf[];
  pin: Vec2 | null;
  pose: Pose | null;
  labels: boolean;
  dpr: number;
  font: string;
  homeLabel: string;
}

function polyline(g: CanvasRenderingContext2D, v: MapView, pts: Vec2[]) {
  g.beginPath();
  pts.forEach(([x, y], i) => { const [a, b] = v.toCanvas(x, y); if (i) g.lineTo(a, b); else g.moveTo(a, b); });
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
    polyline(g, v, [[z.x1, z.y1], [z.x2, z.y1], [z.x2, z.y2], [z.x1, z.y2]]);
    g.closePath();
    g.fillStyle = "rgba(255,69,58,.22)";
    g.strokeStyle = "rgba(255,69,58,.9)";
    g.lineWidth = 2 * dpr;
    g.fill();
    g.stroke();
  }

  if (L.trail.length > 1) {
    g.strokeStyle = "rgba(10,132,255,.45)";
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
    g.strokeStyle = "#0a84ff";
    g.lineWidth = 5 * dpr;
    polyline(g, v, L.route.points);
    g.stroke();
  }

  g.font = `600 ${11 * dpr}px ${L.font}`;
  const label = (text: string, x: number, y: number) => {
    if (!L.labels) return;
    g.lineWidth = 3 * dpr;
    g.strokeStyle = "rgba(255,255,255,.9)";
    g.strokeText(text, x + 7 * dpr, y - 6 * dpr);
    g.fillStyle = "#1d1d1f";
    g.fillText(text, x + 7 * dpr, y - 6 * dpr);
  };
  for (const l of L.locations) {
    const [x, y] = v.toCanvas(l.x, l.y);
    g.fillStyle = l.id === "home" ? "#1f9d47" : "#e8890c";
    g.beginPath(); g.arc(x, y, 4.5 * dpr, 0, Math.PI * 2); g.fill();
    label(l.id === "home" ? L.homeLabel : l.name, x, y);
  }
  for (const s of L.shelves) {
    const [x, y] = v.toCanvas(s.x, s.y), r = 5 * dpr;
    g.fillStyle = "#8e5cf7";
    g.fillRect(x - r, y - r, 2 * r, 2 * r);
    label(s.name, x, y);
  }

  if (L.pin) {
    const [x, y] = v.toCanvas(L.pin[0], L.pin[1]);
    g.fillStyle = "#ff453a"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
    g.beginPath(); g.moveTo(x, y); g.lineTo(x, y - 9 * dpr); g.stroke();
    g.beginPath(); g.arc(x, y - 15 * dpr, 7 * dpr, 0, Math.PI * 2); g.fill(); g.stroke();
  }

  if (L.pose) {
    const [px, py, yaw] = L.pose;
    const [x, y] = v.toCanvas(px, py);
    const [ax, ay] = v.toCanvas(px + Math.cos(yaw), py + Math.sin(yaw));
    const r = 7 * dpr;
    g.fillStyle = "rgba(10,132,255,.18)";
    g.beginPath(); g.arc(x, y, r * 2.6, 0, Math.PI * 2); g.fill();
    g.save();
    g.translate(x, y);
    g.rotate(Math.atan2(ay - y, ax - x));
    g.fillStyle = "#0a84ff"; g.strokeStyle = "#fff"; g.lineWidth = 2 * dpr;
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
