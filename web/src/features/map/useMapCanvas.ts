import { useEffect, useRef, useState, type PointerEvent, type WheelEvent } from "react";
import type { MapInfo, Vec2 } from "../../api/protocol";
import { centerKeeping, fitPpm, makeView, mapCenter, type MapView } from "./mapView";
import { fitCanvas, paintMap, type MapLayers } from "./paint";

const DRAG_PX = 6; // moves shorter than this are clicks
const MIN_SCALE = 0.5, MAX_SCALE = 40; // times the size that fits

export interface MapCanvasOptions {
  map: MapInfo | null;
  /** What to draw; called on every render (state arrives ten times a second). */
  layers: (dpr: number) => MapLayers | null;
  /** A click that did not move the map. */
  onClick?: (p: Vec2) => void;
  /** Pointer down: return true to take the drag for yourself (moving a stop, drawing a zone) instead of panning. */
  onGrab?: (p: Vec2, view: MapView, canvasPx: Vec2) => boolean;
  onGrabMove?: (p: Vec2) => void;
  /** `moved`: the pointer went DRAG_PX or more; a press let go in place only grabbed (selected) it. */
  onGrabEnd?: (p: Vec2, moved: boolean) => void;
  /** The pointer moving with no button down (to change the cursor over something that can be grabbed). */
  onHover?: (p: Vec2, view: MapView, canvasPx: Vec2) => void;
}

/**
 * A map on a canvas: wheel to zoom about the cursor, drag to pan, pinch with two fingers to zoom about them (and
 * pan as they move), click, and drags handed to the caller. Used by the full map and the patrol pages.
 */
export function useMapCanvas(o: MapCanvasOptions) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef<MapView | null>(null);
  const [cam, setCamState] = useState<{ center: Vec2; scale: number } | null>(null); // scale: x the fitted size
  const camNow = useRef(cam); // the newest, before React has drawn it: a gesture that changes hands goes on from it
  const setCam = (c: { center: Vec2; scale: number } | null | ((c: { center: Vec2; scale: number } | null) => { center: Vec2; scale: number } | null)) => {
    const next = typeof c === "function" ? c(camNow.current) : c;
    camNow.current = next;
    setCamState(next);
  };
  const gesture = useRef<{ id: number; x: number; y: number; center: Vec2; moved: boolean; grabbed: boolean } | null>(null);
  const fingers = useRef(new Map<number, Vec2>()); // every pointer down on the map, where it is (client px)
  const pinch = useRef<{ d0: number; scale0: number; world: Vec2 } | null>(null);
  const [panning, setPanning] = useState(false);

  useEffect(() => {
    if (o.map && !cam) setCam({ center: mapCenter(o.map), scale: 1 });
  }, [o.map, cam]);

  useEffect(() => {
    const c = canvas.current, g = c?.getContext("2d");
    if (!c || !g || !o.map || !cam) return;
    const dpr = fitCanvas(c);
    view.current = makeView(c.width, c.height, fitPpm(o.map, c.width, c.height) * cam.scale, cam.center);
    const layers = o.layers(dpr);
    if (layers) paintMap(g, view.current, layers);
  });

  const canvasPx = (e: { clientX: number; clientY: number }): Vec2 | null => {
    const c = canvas.current;
    if (!c) return null;
    const r = c.getBoundingClientRect(), dpr = devicePixelRatio || 1;
    return [(e.clientX - r.left) * dpr, (e.clientY - r.top) * dpr];
  };
  const worldAt = (e: { clientX: number; clientY: number }): Vec2 | null => {
    const px = canvasPx(e);
    return px && view.current ? view.current.toWorld(px[0], px[1]) : null;
  };

  const zoomBy = (factor: number, at?: Vec2) => {
    if (!cam) return;
    const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, cam.scale * factor));
    const k = cam.scale / scale; // keep the point under the cursor still
    const center: Vec2 = at ? [at[0] + (cam.center[0] - at[0]) * k, at[1] + (cam.center[1] - at[1]) * k] : cam.center;
    setCam({ center, scale });
  };
  const fit = () => { if (o.map) setCam({ center: mapCenter(o.map), scale: 1 }); };
  const focus = (p: Vec2, scale?: number) => setCam((c) => ({ center: p, scale: scale ?? c?.scale ?? 1 }));

  const twoFingers = (): [Vec2, number] => { // their middle (client px) and how far apart
    const [a, b] = [...fingers.current.values()] as [Vec2, Vec2];
    return [[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], Math.hypot(a[0] - b[0], a[1] - b[1])];
  };
  const pinchMove = () => {
    const pn = pinch.current, c = canvas.current;
    if (!pn || !c || !o.map) return;
    const [mid, d] = twoFingers();
    const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, pn.scale0 * (d / pn.d0)));
    const r = c.getBoundingClientRect(), dpr = devicePixelRatio || 1;
    const ppm = fitPpm(o.map, c.width, c.height) * scale;
    setCam({ center: centerKeeping(pn.world, (mid[0] - r.left) * dpr, (mid[1] - r.top) * dpr, c.width, c.height, ppm), scale });
  };
  const lift = (e: PointerEvent<HTMLCanvasElement>, click: boolean) => {
    fingers.current.delete(e.pointerId);
    if (pinch.current) {
      if (fingers.current.size < 2) { // a finger left: the other one pans on from where it is
        pinch.current = null;
        const [id, at] = [...fingers.current.entries()][0] ?? [];
        const now = camNow.current;
        gesture.current = id != null && at && now ? { id, x: at[0], y: at[1], center: now.center, moved: true, grabbed: false } : null;
        if (!gesture.current) setPanning(false);
      }
      return;
    }
    const gst = gesture.current;
    if (!gst || gst.id !== e.pointerId) return;
    gesture.current = null;
    setPanning(false);
    const p = worldAt(e);
    if (!p) return;
    if (gst.grabbed) o.onGrabEnd?.(p, gst.moved);
    else if (!gst.moved && click) o.onClick?.(p);
  };

  const handlers = {
    onWheel: (e: WheelEvent<HTMLCanvasElement>) => zoomBy(Math.exp(-e.deltaY * 0.0015), worldAt(e) ?? undefined),
    onPointerDown: (e: PointerEvent<HTMLCanvasElement>) => {
      e.currentTarget.setPointerCapture(e.pointerId);
      fingers.current.set(e.pointerId, [e.clientX, e.clientY]);
      if (fingers.current.size === 2 && !gesture.current?.grabbed && cam) { // a second finger: pinch, not a click
        const [mid, d] = twoFingers();
        const world = worldAt({ clientX: mid[0], clientY: mid[1] });
        if (world) {
          pinch.current = { d0: Math.max(d, 1), scale0: cam.scale, world };
          gesture.current = null;
          setPanning(true);
        }
        return;
      }
      if (fingers.current.size > 1) return;
      const p = worldAt(e), px = canvasPx(e);
      if (!p || !px || !cam || !view.current) return;
      const grabbed = !!o.onGrab?.(p, view.current, px);
      gesture.current = { id: e.pointerId, x: e.clientX, y: e.clientY, center: cam.center, moved: false, grabbed };
    },
    onPointerMove: (e: PointerEvent<HTMLCanvasElement>) => {
      if (fingers.current.has(e.pointerId)) fingers.current.set(e.pointerId, [e.clientX, e.clientY]);
      if (pinch.current) { pinchMove(); return; }
      const gst = gesture.current, v = view.current;
      if (!gst && v && o.onHover) {
        const p = worldAt(e), px = canvasPx(e);
        if (p && px) o.onHover(p, v, px);
      }
      if (!gst || gst.id !== e.pointerId || !v || !cam) return;
      if (gst.grabbed) { // what is grabbed moves once the pointer has, as the map pans: a press in place is a click
        if (!gst.moved && Math.hypot(e.clientX - gst.x, e.clientY - gst.y) < DRAG_PX) return;
        gst.moved = true;
        const p = worldAt(e);
        if (p) o.onGrabMove?.(p);
        return;
      }
      const dx = e.clientX - gst.x, dy = e.clientY - gst.y;
      if (!gst.moved && Math.hypot(dx, dy) < DRAG_PX) return;
      gst.moved = true;
      setPanning(true);
      const dpr = devicePixelRatio || 1;
      setCam({ scale: (camNow.current ?? cam).scale, center: [gst.center[0] - (dx * dpr) / v.ppm, gst.center[1] + (dy * dpr) / v.ppm] });
    },
    onPointerUp: (e: PointerEvent<HTMLCanvasElement>) => lift(e, true),
    onPointerCancel: (e: PointerEvent<HTMLCanvasElement>) => lift(e, false),
  };

  return { canvas, handlers, zoomBy, fit, focus, panning, view };
}
