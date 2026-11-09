import type { MapInfo, Vec2 } from "../../api/protocol";

export interface MapView {
  ppm: number; // canvas pixels per meter
  rot: number; // how far the world is turned on screen (rad, counter-clockwise)
  toCanvas: (x: number, y: number) => Vec2;
  toWorld: (px: number, py: number) => Vec2;
  /** ctx.setTransform arguments that draw the map image (pixel units) in place. */
  imageTransform: (map: MapInfo) => [number, number, number, number, number, number];
}

/**
 * Map coordinates (m, y up) <-> canvas pixels (y down), centered on `center`.
 * rot = 0 is north up; rot = PI/2 - heading puts the robot's heading up.
 */
export function makeView(W: number, H: number, ppm: number, center: Vec2, rot = 0): MapView {
  const [cx, cy] = center;
  const c = Math.cos(rot), s = Math.sin(rot);
  return {
    ppm, rot,
    toCanvas: (x, y) => {
      const dx = x - cx, dy = y - cy;
      return [W / 2 + ppm * (c * dx - s * dy), H / 2 - ppm * (s * dx + c * dy)];
    },
    toWorld: (px, py) => {
      const rx = (px - W / 2) / ppm, ry = -(py - H / 2) / ppm;
      return [cx + c * rx + s * ry, cy - s * rx + c * ry];
    },
    imageTransform: (m) => {
      const r = m.resolution, top = m.origin_y + m.height * r;
      const a00 = ppm * c, a01 = -ppm * s, a10 = -ppm * s, a11 = -ppm * c;
      const bx = W / 2 - (a00 * cx + a01 * cy), by = H / 2 - (a10 * cx + a11 * cy);
      return [a00 * r, a10 * r, -a01 * r, -a11 * r, a00 * m.origin_x + a01 * top + bx, a10 * m.origin_x + a11 * top + by];
    },
  };
}

export const mapCenter = (m: MapInfo): Vec2 =>
  [m.origin_x + (m.width * m.resolution) / 2, m.origin_y + (m.height * m.resolution) / 2];

/** Scale at which the whole map fits the canvas. */
export const fitPpm = (m: MapInfo, W: number, H: number) =>
  Math.min(W / (m.width * m.resolution), H / (m.height * m.resolution));

/** Smallest difference between two angles, for animating rotation the short way round. */
export const angleDiff = (a: number, b: number) => Math.atan2(Math.sin(a - b), Math.cos(a - b));

/** The center that puts `world` under canvas pixel (px, py) at this scale, north up: what keeps the spot between
 *  two fingers under them while they pinch. */
export function centerKeeping(world: Vec2, px: number, py: number, W: number, H: number, ppm: number): Vec2 {
  return [world[0] - (px - W / 2) / ppm, world[1] + (py - H / 2) / ppm];
}
