import type { MapInfo, Vec2, Zone } from "../../api/protocol";

/** Occupancy as sent by the server: row 0 = top of the image; 0 free, 1 occupied, 2 unknown. */
export interface OccGrid {
  width: number;
  height: number;
  resolution: number;
  origin_x: number;
  origin_y: number;
  cells: Uint8Array;
}

export type Polyline = [Vec2, Vec2, ...Vec2[]];

export interface Route {
  points: Polyline; // from the robot to the goal
  length: number; // m
}

export function decodeGrid(m: MapInfo): OccGrid {
  const raw = atob(m.occupancy);
  const cells = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) cells[i] = raw.charCodeAt(i);
  return { width: m.width, height: m.height, resolution: m.resolution, origin_x: m.origin_x, origin_y: m.origin_y, cells };
}

/** Coarse grid of blocked cells: walls and unknown space grown by `inflate` meters, plus keep-out zones. */
export interface Blocked {
  w: number;
  h: number;
  cell: number; // m per coarse cell
  grid: OccGrid;
  k: number;
  blocked: Uint8Array;
}

export function buildBlocked(grid: OccGrid, zones: Zone[], inflate: number, k = 2): Blocked {
  const w = Math.floor(grid.width / k), h = Math.floor(grid.height / k);
  const solid = new Uint8Array(w * h);
  for (let r = 0; r < h * k; r++) {
    const row = r * grid.width, cr = Math.floor(r / k) * w;
    for (let c = 0; c < w * k; c++) if (grid.cells[row + c] !== 0) solid[cr + Math.floor(c / k)] = 1;
  }
  const cell = grid.resolution * k;
  const rad = Math.ceil(inflate / cell);
  const offsets: number[][] = [];
  for (let dr = -rad; dr <= rad; dr++) for (let dc = -rad; dc <= rad; dc++) if (dr * dr + dc * dc <= rad * rad) offsets.push([dr, dc]);
  const blocked = new Uint8Array(w * h);
  for (let r = 0; r < h; r++) {
    for (let c = 0; c < w; c++) {
      if (!solid[r * w + c]) continue;
      for (const [dr, dc] of offsets) {
        const rr = r + dr!, cc = c + dc!;
        if (rr >= 0 && rr < h && cc >= 0 && cc < w) blocked[rr * w + cc] = 1;
      }
    }
  }
  const b: Blocked = { w, h, cell, grid, k, blocked };
  for (const z of zones) {
    const [r0, c0] = toCell(b, [z.x1 - inflate, z.y2 + inflate]);
    const [r1, c1] = toCell(b, [z.x2 + inflate, z.y1 - inflate]);
    for (let r = Math.max(0, r0); r <= Math.min(h - 1, r1); r++) {
      for (let c = Math.max(0, c0); c <= Math.min(w - 1, c1); c++) blocked[r * w + c] = 1;
    }
  }
  return b;
}

export function toCell(b: Blocked, [x, y]: Vec2): [number, number] {
  const g = b.grid;
  const col = Math.floor((x - g.origin_x) / b.cell);
  const row = Math.floor((g.height * g.resolution - (y - g.origin_y)) / b.cell);
  return [row, col];
}

export function toWorld(b: Blocked, [row, col]: [number, number]): Vec2 {
  const g = b.grid;
  return [g.origin_x + (col + 0.5) * b.cell, g.origin_y + g.height * g.resolution - (row + 0.5) * b.cell];
}

class Heap {
  private items: [number, number][] = [];
  get size() { return this.items.length; }
  push(f: number, v: number) {
    const a = this.items;
    a.push([f, v]);
    let i = a.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (a[p]![0] <= a[i]![0]) break;
      [a[p], a[i]] = [a[i]!, a[p]!];
      i = p;
    }
  }
  pop(): number {
    const a = this.items, top = a[0]![1], last = a.pop()!;
    if (a.length) {
      a[0] = last;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < a.length && a[l]![0] < a[m]![0]) m = l;
        if (r < a.length && a[r]![0] < a[m]![0]) m = r;
        if (m === i) break;
        [a[m], a[i]] = [a[i]!, a[m]!];
        i = m;
      }
    }
    return top;
  }
}

const SQRT2 = Math.SQRT2;
const MOVES: [number, number, number][] = [[-1, 0, 1], [1, 0, 1], [0, -1, 1], [0, 1, 1], [-1, -1, SQRT2], [-1, 1, SQRT2], [1, -1, SQRT2], [1, 1, SQRT2]];

/** Shortest 8-connected path between two cells (no corner cutting). The start may be blocked: the robot is there. */
export function astar(b: Blocked, start: [number, number], goal: [number, number]): [number, number][] | null {
  const { w, h, blocked } = b;
  const inside = (r: number, c: number) => r >= 0 && r < h && c >= 0 && c < w;
  if (!inside(...start) || !inside(...goal) || blocked[goal[0] * w + goal[1]]) return null;
  const s = start[0] * w + start[1], g = goal[0] * w + goal[1];
  const free = (i: number) => !blocked[i] || i === s;
  const dist = new Float64Array(w * h).fill(Infinity);
  const prev = new Int32Array(w * h).fill(-1);
  const heap = new Heap();
  const hfun = (i: number) => {
    const dr = Math.abs(Math.floor(i / w) - goal[0]), dc = Math.abs((i % w) - goal[1]);
    return Math.max(dr, dc) + (SQRT2 - 1) * Math.min(dr, dc);
  };
  dist[s] = 0;
  heap.push(hfun(s), s);
  // Let the robot leave a blocked start (next to a wall or on the dock) through blocked cells nearby.
  const escape = new Set<number>([s]);
  while (heap.size) {
    const cur = heap.pop();
    if (cur === g) break;
    const r = Math.floor(cur / w), c = cur % w;
    for (const [dr, dc, cost] of MOVES) {
      const nr = r + dr, nc = c + dc;
      if (!inside(nr, nc)) continue;
      const n = nr * w + nc;
      const fromEscape = escape.has(cur) && blocked[n] && Math.max(Math.abs(nr - start[0]), Math.abs(nc - start[1])) <= 6;
      if (!free(n) && !fromEscape) continue;
      if (dr && dc && ((blocked[r * w + nc] && !escape.has(cur)) || (blocked[nr * w + c] && !escape.has(cur)))) continue;
      const nd = dist[cur]! + cost;
      if (nd < dist[n]!) {
        dist[n] = nd;
        prev[n] = cur;
        if (fromEscape) escape.add(n);
        heap.push(nd + hfun(n), n);
      }
    }
  }
  if (!Number.isFinite(dist[g]!)) return null;
  const cells: [number, number][] = [];
  for (let i = g; i !== -1; i = prev[i]!) cells.push([Math.floor(i / w), i % w]);
  return cells.reverse();
}

/** True when the straight line between two cells crosses no blocked cell. */
function lineOfSight(b: Blocked, [r0, c0]: [number, number], [r1, c1]: [number, number]): boolean {
  const n = Math.max(Math.abs(r1 - r0), Math.abs(c1 - c0)) * 2;
  for (let i = 1; i < n; i++) {
    const r = Math.round(r0 + ((r1 - r0) * i) / n), c = Math.round(c0 + ((c1 - c0) * i) / n);
    if (b.blocked[r * b.w + c]) return false;
  }
  return true;
}

/** Drop cells that a straight line can skip, so the route has few corners. */
export function simplify(b: Blocked, cells: [number, number][]): [number, number][] {
  if (cells.length <= 2) return cells;
  const out = [cells[0]!];
  let anchor = 0;
  for (let i = 2; i < cells.length; i++) {
    if (!lineOfSight(b, cells[anchor]!, cells[i]!)) {
      out.push(cells[i - 1]!);
      anchor = i - 1;
    }
  }
  out.push(cells[cells.length - 1]!);
  return out;
}

export function planRoute(b: Blocked, start: Vec2, goal: Vec2): Route | null {
  const cells = astar(b, toCell(b, start), toCell(b, goal));
  if (!cells) return null;
  const corners = simplify(b, cells).slice(1, -1).map((c) => toWorld(b, c));
  const points: Polyline = [start, goal];
  points.splice(1, 0, ...corners);
  let length = 0;
  for (let i = 1; i < points.length; i++) length += Math.hypot(points[i]![0] - points[i - 1]![0], points[i]![1] - points[i - 1]![1]);
  return { points, length };
}
