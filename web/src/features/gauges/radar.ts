import type { Footprint, Vec2 } from "../../api/protocol";

export type Sector = "front" | "left" | "back" | "right";
export type SectorDist = Record<Sector, number | null>;

const RANGE = 1.5;

/** Distance from each point to the body outline, nearest per side; points beyond 1.5 m are ignored. */
export function sectorDistances(points: Vec2[], fp: Footprint): SectorDist {
  const out: SectorDist = { front: null, left: null, back: null, right: null };
  const cx = (fp.x0 + fp.x1) / 2;
  for (const [x, y] of points) {
    const dx = Math.max(fp.x0 - x, 0, x - fp.x1);
    const dy = Math.max(fp.y0 - y, 0, y - fp.y1);
    const d = Math.hypot(dx, dy);
    if (d > RANGE) continue;
    const a = (Math.atan2(y, x - cx) * 180) / Math.PI;
    const k: Sector = Math.abs(a) <= 45 ? "front" : a > 45 && a < 135 ? "left" : a < -45 && a > -135 ? "right" : "back";
    const cur = out[k];
    if (cur == null || d < cur) out[k] = d;
  }
  return out;
}

export function zoneColor(d: number | null): string {
  if (d == null) return "rgba(255,255,255,.1)";
  if (d < 0.15) return "#ff453a";
  if (d < 0.4) return "#ffd60a";
  if (d < 0.8) return "rgba(48,209,88,.8)";
  return "rgba(255,255,255,.1)";
}
