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
