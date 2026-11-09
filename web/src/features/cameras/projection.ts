import type { CameraInfo, CameraSpec, Footprint, MapInfo, Pose } from "../../api/protocol";

export type Px = [number, number];
export type PathPoint = [number, number, number]; // x, y, heading

type Vec3 = [number, number, number];
const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/** The camera's forward, left and up axes in base_link (columns of Rz(yaw) Ry(pitch) Rx(roll)). */
function axes(cam: CameraSpec): [Vec3, Vec3, Vec3] {
  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
  const cr = Math.cos(cam.roll), sr = Math.sin(cam.roll);
  return [
    [cy * cp, sy * cp, -sp],
    [cy * sp * sr - sy * cr, sy * sp * sr + cy * cr, cp * sr],
    [cy * sp * cr + sy * sr, sy * sp * cr - cy * sr, cp * cr],
  ];
}

/** How far the lens moves a point out from the image centre at squared normalized radius r2: plumb_bob (k1, k2,
 *  p1, p2, k3) or, with eight coefficients, rational_polynomial (k4, k5, k6 divide), as ROS's camera_info has them. */
function radialFactor(D: number[], r2: number): number {
  const [k1 = 0, k2 = 0, , , k3 = 0, k4 = 0, k5 = 0, k6 = 0] = D;
  const r4 = r2 * r2, r6 = r4 * r2;
  return (1 + k1 * r2 + k2 * r4 + k3 * r6) / (1 + k4 * r2 + k5 * r4 + k6 * r6);
}

/** A point in base_link (m; z above the floor, 0 by default) to camera image pixels, with the lens's distortion;
 *  null if not visible. */
export function project(cam: CameraSpec, info: CameraInfo, x: number, y: number, z = 0): Px | null {
  const [fwd, left, up] = axes(cam);
  const d: Vec3 = [x - cam.x, y - cam.y, z - cam.z];
  const Z = dot(d, fwd);
  if (Z < 0.12) return null;
  const xn = -dot(d, left) / Z, yn = -dot(d, up) / Z, r2 = xn * xn + yn * yn;
  const [, , p1 = 0, p2 = 0] = info.D;
  const radial = radialFactor(info.D, r2);
  if (!(radial >= 0.3)) return null;
  const xd = xn * radial + 2 * p1 * xn * yn + p2 * (r2 + 2 * xn * xn);
  const yd = yn * radial + p1 * (r2 + 2 * yn * yn) + 2 * p2 * xn * yn;
  const [fx = 1, , cx = 0, , fy = 1, cy = 0] = info.K;
  return [fx * xd + cx, fy * yd + cy];
}

/**
 * Camera image pixels back to the floor point they show, in base_link (m): the inverse of project().
 * Null above the horizon, behind the camera, or farther than maxRange.
 */
export function unproject(cam: CameraSpec, info: CameraInfo, u: number, v: number, maxRange = 10): Px | null {
  const [fx = 1, , cx = 0, , fy = 1, cy = 0] = info.K;
  const [, , p1 = 0, p2 = 0] = info.D;
  const xd = (u - cx) / fx, yd = (v - cy) / fy;
  let x = xd, y = yd;
  for (let i = 0; i < 20; i++) { // undo the distortion by fixed-point iteration
    const r2 = x * x + y * y;
    const radial = radialFactor(info.D, r2);
    if (!(radial > 0.3)) return null;
    x = (xd - (2 * p1 * x * y + p2 * (r2 + 2 * x * x))) / radial;
    y = (yd - (p1 * (r2 + 2 * y * y) + 2 * p2 * x * y)) / radial;
  }
  const [fwd, left, up] = axes(cam);
  const ray = [0, 1, 2].map((i) => fwd[i]! - x * left[i]! - y * up[i]!) as Vec3; // optical (x, y, 1) in base_link
  if (!(ray[2] < -1e-3)) return null; // at or above the horizon
  const s = cam.z / -ray[2];
  if (s * Math.hypot(ray[0], ray[1]) > maxRange) return null;
  return [cam.x + s * ray[0], cam.y + s * ray[1]];
}

/**
 * Floor points (base_link) the camera cannot see because something the lidar sees stands in front of them,
 * so floor markings stop at the foot of a cabinet instead of being painted over it. Bearings are taken from
 * the camera in 1° bins, each widened to its neighbours to cover the gaps between lidar beams. Where the lidar
 * has nothing at a bearing (behind a robot whose lidar cannot see there, say), `wall` stands in for it: whether
 * a wall on the map is in the way (see wallBetween()).
 */
export function occluder(scan: Px[], cam: CameraSpec, tolerance = 0.05, wall?: (p: Px) => boolean): (p: Px) => boolean {
  const bin = (dx: number, dy: number) => Math.round((Math.atan2(dy, dx) * 180) / Math.PI);
  const nearest = new Map<number, number>();
  for (const [x, y] of scan) {
    const dx = x - cam.x, dy = y - cam.y, r = Math.hypot(dx, dy), b = bin(dx, dy);
    for (const k of [b - 1, b, b + 1]) nearest.set(k, Math.min(nearest.get(k) ?? Infinity, r));
  }
  return (p) => {
    const dx = p[0] - cam.x, dy = p[1] - cam.y, r = nearest.get(bin(dx, dy));
    if (r !== undefined) return Math.hypot(dx, dy) > r + tolerance;
    return !!wall && wall(p);
  };
}

/** The map's cells: row 0 is the top row of the map image; 1 is occupied. */
export interface Grid {
  width: number;
  height: number;
  resolution: number;
  origin_x: number; // map coordinates of the bottom-left corner
  origin_y: number;
  cells: Uint8Array;
}

export function decodeGrid(m: MapInfo): Grid {
  const raw = atob(m.occupancy), cells = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) cells[i] = raw.charCodeAt(i);
  return { width: m.width, height: m.height, resolution: m.resolution, origin_x: m.origin_x, origin_y: m.origin_y, cells };
}

/**
 * Whether a wall on the map stands between the camera and a floor point (base_link), for a robot at `pose`. The
 * last `margin` before the point does not count, so a zone drawn against a wall still shows along it.
 */
export function wallBetween(grid: Grid, pose: Pose, cam: CameraSpec, margin = 0.1): (p: Px) => boolean {
  const [cx, cy] = toMapFrame(pose, [cam.x, cam.y]);
  const step = grid.resolution / 2;
  return (p) => {
    const [px, py] = toMapFrame(pose, p);
    const d = Math.hypot(px - cx, py - cy);
    for (let t = step; t < d - margin; t += step) {
      const x = cx + ((px - cx) * t) / d, y = cy + ((py - cy) * t) / d;
      const col = Math.floor((x - grid.origin_x) / grid.resolution);
      const row = grid.height - 1 - Math.floor((y - grid.origin_y) / grid.resolution);
      if (col < 0 || row < 0 || col >= grid.width || row >= grid.height) return false; // off the map: nothing known
      if (grid.cells[row * grid.width + col] === 1) return true;
    }
    return false;
  };
}

/** Image pixels to screen pixels for an image shown with object-fit: cover; mirrored like a rear-view mirror. */
export function coverTransform(info: CameraInfo | undefined, W: number, H: number, mirrored: boolean) {
  const iw = info?.width ?? 1280, ih = info?.height ?? 720;
  const s = Math.max(W / iw, H / ih);
  const ox = (W - iw * s) / 2, oy = (H - ih * s) / 2;
  return ([u, v]: Px): Px => {
    const px = ox + u * s;
    return [mirrored ? W - px : px, oy + v * s];
  };
}

/** Screen pixels back to image pixels: the inverse of coverTransform(). */
export function uncoverTransform(info: CameraInfo | undefined, W: number, H: number, mirrored: boolean) {
  const iw = info?.width ?? 1280, ih = info?.height ?? 720;
  const s = Math.max(W / iw, H / ih);
  const ox = (W - iw * s) / 2, oy = (H - ih * s) / 2;
  return ([sx, sy]: Px): Px => [((mirrored ? W - sx : sx) - ox) / s, (sy - oy) / s];
}

/** Map frame to base_link for a robot at pose (x, y, yaw). */
export function toRobotFrame([px, py, yaw]: [number, number, number], [x, y]: Px): Px {
  const c = Math.cos(yaw), s = Math.sin(yaw), dx = x - px, dy = y - py;
  return [c * dx + s * dy, -s * dx + c * dy];
}

/** base_link to the map frame for a robot at pose (x, y, yaw). */
export function toMapFrame([px, py, yaw]: [number, number, number], [x, y]: Px): Px {
  const c = Math.cos(yaw), s = Math.sin(yaw);
  return [px + c * x - s * y, py + s * x + c * y];
}

/** Points along a polyline at most `step` apart, so lens distortion bends drawn lines correctly. */
export function densify(points: Px[], step = 0.05): Px[] {
  const out: Px[] = [];
  for (let i = 1; i < points.length; i++) {
    const [ax, ay] = points[i - 1]!, [bx, by] = points[i]!;
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, by - ay) / step));
    for (let k = i === 1 ? 0 : 1; k <= n; k++) out.push([ax + ((bx - ax) * k) / n, ay + ((by - ay) * k) / n]);
  }
  return out;
}

/** Path of the body center for dist meters at speed v and turn rate w (negative v = reversing). The heading
 *  turns with w either way, as it physically does: reversing while turning left swings the rear to the right. */
export function pathPoints(v: number, w: number, dist: number, step = 0.02): PathPoint[] {
  const dir = v < 0 ? -1 : 1;
  const k = Math.abs(v) > 1e-3 ? w / Math.abs(v) : 0;
  const pts: PathPoint[] = [[0, 0, 0]];
  let x = 0, y = 0, th = 0;
  for (let s = 0; s < dist - 1e-9; s += step) {
    th += k * step;
    x += dir * step * Math.cos(th);
    y += dir * step * Math.sin(th);
    pts.push([x, y, th]);
  }
  return pts;
}

/** Left and right corners of the leading edge (front, or rear when reversing) at a path point. */
export function bodyEdges(fp: Footprint, [x, y, th]: PathPoint, reversing: boolean): [Px, Px] {
  const nose = reversing ? fp.x0 : fp.x1;
  const at = (side: number): Px => [
    x - Math.sin(th) * side + nose * Math.cos(th),
    y + Math.cos(th) * side + nose * Math.sin(th),
  ];
  return [at(fp.y1), at(fp.y0)];
}

/**
 * The path to draw for (v, w). Tight turns are drawn with at least `minRadius`, so the lines show which way the
 * robot is turning instead of curling up: a low camera cannot see a tight path anyway.
 */
export function displayPath(v: number, w: number, length: number, maxTurn = Math.PI / 4, minRadius = 0.8): PathPoint[] {
  const k = Math.abs(v) > 1e-3 ? w / Math.abs(v) : 0;
  const shown = Math.sign(k) * Math.min(Math.abs(k), 1 / minRadius);
  return pathPoints(v, shown * Math.abs(v), length).filter(([, , th]) => Math.abs(th) <= maxTurn + 1e-9);
}

/**
 * How many points of `path` the robot gets through before its leading edge comes within `margin` of a lidar
 * point or a keep-out zone: the cockpit stops it there, so the drawing ends there too.
 */
export function stopIndex(path: PathPoint[], fp: Footprint, reversing: boolean, scan: Px[], zones: Px[][], margin = 0.05): number {
  const near = (q: Px, pts: Px[]) => pts.some(([x, y]) => Math.hypot(x - q[0], y - q[1]) < margin);
  for (let i = 1; i < path.length; i++) {
    const [l, r] = bodyEdges(fp, path[i]!, reversing);
    for (const q of [l, r, [(l[0] + r[0]) / 2, (l[1] + r[1]) / 2] as Px]) {
      if (near(q, scan) || zones.some((z) => inside(z, q) || near(q, z))) return i;
    }
  }
  return path.length;
}

/** Point in polygon (even-odd rule). */
export function inside(poly: Px[], [x, y]: Px): boolean {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i]!, [xj, yj] = poly[j]!;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
