import type { FleetAlign, MapInfo } from "../../api/protocol";

/** A 2D affine map as canvas setTransform takes it: x' = a x + c y + e, y' = b x + d y + f. */
export type Affine = [number, number, number, number, number, number];

/** m after n: first n, then m. */
export function mul(m: Affine, n: Affine): Affine {
  const [a, b, c, d, e, f] = m;
  const [A, B, C, D, E, F] = n;
  return [a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D, a * E + c * F + e, b * E + d * F + f];
}

export function apply(m: Affine, x: number, y: number): [number, number] {
  return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
}

export function invert(m: Affine): Affine {
  const [a, b, c, d, e, f] = m;
  const det = a * d - b * c;
  return [d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det];
}

/** A map image's pixels (row 0 at the top) onto its map's frame, in m. */
export function pixelsToMap(m: MapInfo): Affine {
  return [m.resolution, 0, 0, -m.resolution, m.origin_x, m.origin_y + m.height * m.resolution];
}

/** A robot's map onto the reference map. */
export function alignToRef(a: FleetAlign): Affine {
  const c = Math.cos(a.theta), s = Math.sin(a.theta);
  return [c, s, -s, c, a.x, a.y];
}

/** The reference map fitted into a w × h canvas: its frame (m) onto canvas pixels. */
export function fit(ref: MapInfo, w: number, h: number): Affine {
  const k = Math.min(w / ref.width, h / ref.height); // canvas pixels per map pixel
  const ox = (w - ref.width * k) / 2, oy = (h - ref.height * k) / 2;
  return mul([k, 0, 0, k, ox, oy], invert(pixelsToMap(ref)));
}
