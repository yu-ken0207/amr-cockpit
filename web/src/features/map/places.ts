import type { Location, Vec2 } from "../../api/protocol";
import type { MapView } from "./mapView";

const wide = (name: string) => [...name].reduce((n, c) => n + (c > "\u2e7f" ? 13 : 7.5), 0);

/** The saved place whose mark or name (as paint.ts draws them) is at `p`; the dock is not one to edit. */
export function placeAt(view: Pick<MapView, "toCanvas">, p: Vec2, places: Location[], dpr: number): Location | null {
  const [px, py] = view.toCanvas(p[0], p[1]);
  let best: Location | null = null, near = Infinity;
  for (const l of places) {
    if (l.id === "home") continue;
    const [x, y] = view.toCanvas(l.x, l.y);
    const dx = (px - x) / dpr, dy = (py - y) / dpr;
    const mark = Math.abs(dx) <= 16 && dy >= -28 && dy <= 10, name = dx > 0 && dx <= 12 + wide(l.name) && dy >= -26 && dy <= 6;
    const d = mark ? Math.hypot(dx, dy + 10) : name ? 40 + Math.abs(dy + 10) : Infinity; // a mark before another's name
    if (d < near) { near = d; best = l; }
  }
  return best;
}

/** Where a place's heading arrow ends, in canvas pixels: the grip that turns it (paint.ts draws it there). */
export function headingTip(view: Pick<MapView, "toCanvas" | "rot">, l: Location, dpr: number): Vec2 {
  const [x, y] = view.toCanvas(l.x, l.y), a = l.theta + view.rot;
  return [x + Math.cos(a) * 46 * dpr, y - 9 * dpr - Math.sin(a) * 46 * dpr];
}

/** What a press at `p` takes hold of, on the place being changed: its arrow, its mark, or nothing. */
export function gripOf(view: Pick<MapView, "toCanvas" | "rot">, p: Vec2, l: Location, dpr: number): "turn" | "move" | null {
  const [px, py] = view.toCanvas(p[0], p[1]), [tx, ty] = headingTip(view, l, dpr), [x, y] = view.toCanvas(l.x, l.y);
  const turn = Math.hypot(px - tx, py - ty) / dpr, move = Math.hypot(px - x, py - y + 9 * dpr) / dpr;
  if (move <= 22 && move <= turn) return "move";
  return turn <= 20 ? "turn" : null;
}
