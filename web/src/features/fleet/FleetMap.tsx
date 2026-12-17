import { useEffect, useRef, useState } from "react";
import type { FleetAlign, FleetGoal, FleetState, MapInfo } from "../../api/protocol";
import { alignToRef, apply, fit, invert, mul, pixelsToMap, type Affine } from "./geom";
import styles from "./fleet.module.css";

export const STATE_COLOR: Record<string, string> = {
  idle: "#30d158", task: "#0a84ff", busy: "#ffd60a", driven: "#bf5af2", low_battery: "#ff9f0a", estop: "#ff453a",
  offline: "rgba(245,245,247,.4)",
};

/** A map image, once loaded. */
function useImage(map: MapInfo | null | undefined): HTMLImageElement | null {
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  useEffect(() => {
    if (!map) { setImg(null); return; }
    const i = new Image();
    i.onload = () => setImg(i);
    i.src = `data:image/png;base64,${map.image}`;
  }, [map]);
  return img;
}

/** All the robots on the reference robot's map; a click picks a point there. While a map is aligned, it is drawn
 *  over the reference one, half see-through, where `aligning` puts it. */
export function FleetMap({ state, refMap, goal, onPick, aligning }: {
  state: FleetState;
  refMap: MapInfo | null;
  goal: FleetGoal | null;
  onPick?: (x: number, y: number) => void;
  aligning?: { map: MapInfo | null; align: FleetAlign } | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const refImg = useImage(refMap);
  const overImg = useImage(aligning?.map);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const view: Affine | null = refMap && size.w && size.h ? fit(refMap, size.w, size.h) : null;

  useEffect(() => {
    const c = canvas.current;
    if (!c || !view || !refMap) return;
    const dpr = devicePixelRatio || 1;
    c.width = size.w * dpr;
    c.height = size.h * dpr;
    const g = c.getContext("2d")!;
    const base: Affine = [dpr, 0, 0, dpr, 0, 0];
    g.setTransform(...base);
    g.clearRect(0, 0, size.w, size.h);
    g.imageSmoothingEnabled = false;
    if (refImg) {
      g.setTransform(...mul(base, mul(view, pixelsToMap(refMap))));
      g.drawImage(refImg, 0, 0);
    }
    if (aligning?.map && overImg) {
      g.globalAlpha = 0.5;
      g.setTransform(...mul(base, mul(view, mul(alignToRef(aligning.align), pixelsToMap(aligning.map)))));
      g.drawImage(overImg, 0, 0);
      g.globalAlpha = 1;
    }
    g.setTransform(...base);
    const at = (x: number, y: number) => apply(view, x, y);
    for (const w of state.warnings) { // two stuck together: a ring round both
      const [a, b] = w.robots.map((id) => state.robots.find((r) => r.id === id)?.pose);
      if (!a || !b) continue;
      const [x1, y1] = at(a[0], a[1]), [x2, y2] = at(b[0], b[1]);
      g.strokeStyle = "#ff453a";
      g.lineWidth = 3;
      g.beginPath();
      g.arc((x1 + x2) / 2, (y1 + y2) / 2, Math.hypot(x2 - x1, y2 - y1) / 2 + 18, 0, Math.PI * 2);
      g.stroke();
    }
    for (const k of state.tasks) { // where the tasks go
      if (k.state !== "queued" && k.state !== "running") continue;
      const [x, y] = at(k.goal.x, k.goal.y);
      g.fillStyle = k.state === "running" ? "#0a84ff" : "#8e8e93";
      g.beginPath();
      g.moveTo(x, y);
      g.lineTo(x - 6, y - 14);
      g.lineTo(x + 6, y - 14);
      g.closePath();
      g.fill();
    }
    if (goal) {
      const [x, y] = at(goal.x, goal.y);
      g.strokeStyle = "#0a84ff";
      g.lineWidth = 3;
      g.beginPath();
      g.arc(x, y, 9, 0, Math.PI * 2);
      g.moveTo(x - 14, y);
      g.lineTo(x + 14, y);
      g.moveTo(x, y - 14);
      g.lineTo(x, y + 14);
      g.stroke();
    }
    g.font = "600 12px system-ui, sans-serif";
    g.textAlign = "center";
    for (const r of state.robots) {
      if (!r.pose) continue;
      const [x, y] = at(r.pose[0], r.pose[1]);
      const [hx, hy] = at(r.pose[0] + 0.5 * Math.cos(r.pose[2]), r.pose[1] + 0.5 * Math.sin(r.pose[2]));
      g.fillStyle = STATE_COLOR[r.state] ?? "#fff";
      g.strokeStyle = "#000";
      g.lineWidth = 2;
      g.beginPath();
      g.arc(x, y, 8, 0, Math.PI * 2);
      g.fill();
      g.stroke();
      g.strokeStyle = g.fillStyle;
      g.lineWidth = 3;
      g.beginPath();
      g.moveTo(x, y);
      g.lineTo(x + (hx - x) * 0.6, y + (hy - y) * 0.6);
      g.stroke();
      g.fillStyle = "#fff";
      g.strokeStyle = "rgba(0,0,0,.8)";
      g.lineWidth = 3;
      g.strokeText(r.name, x, y - 14);
      g.fillText(r.name, x, y - 14);
    }
  }, [view?.join(), refImg, overImg, state, goal, aligning, size, refMap]);

  const click = (e: React.MouseEvent) => {
    if (!view || !onPick) return;
    const rect = canvas.current!.getBoundingClientRect();
    const [x, y] = apply(invert(view), e.clientX - rect.left, e.clientY - rect.top);
    onPick(Math.round(x * 100) / 100, Math.round(y * 100) / 100);
  };

  return (
    <div ref={box} className={styles.map}>
      <canvas ref={canvas} style={{ width: size.w, height: size.h, cursor: onPick ? "crosshair" : "default" }} onClick={click} />
    </div>
  );
}
