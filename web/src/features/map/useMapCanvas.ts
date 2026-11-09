import { useEffect, useRef, useState, type PointerEvent, type WheelEvent } from "react";
import type { MapInfo, Vec2 } from "../../api/protocol";
import { fitPpm, makeView, mapCenter, type MapView } from "./mapView";
import { fitCanvas, paintMap, type MapLayers } from "./paint";

const DRAG_PX = 6; // moves shorter than this are clicks

export interface MapCanvasOptions {
  map: MapInfo | null;
  /** What to draw; called on every render (state arrives ten times a second). */
  layers: (dpr: number) => MapLayers | null;
  /** A click that did not move the map. */
  onClick?: (p: Vec2) => void;
  /** Pointer down: return true to take the drag for yourself (moving a stop, drawing a zone) instead of panning. */
  onGrab?: (p: Vec2, view: MapView, canvasPx: Vec2) => boolean;
  onGrabMove?: (p: Vec2) => void;
  onGrabEnd?: (p: Vec2) => void;
  /** The pointer moving with no button down (to change the cursor over something that can be grabbed). */
  onHover?: (p: Vec2, view: MapView, canvasPx: Vec2) => void;
}

/**
 * A map on a canvas: wheel to zoom about the cursor, drag to pan, click, and drags handed to the caller.
 * Used by the full map and the patrol pages.
 */
export function useMapCanvas(o: MapCanvasOptions) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef<MapView | null>(null);
  const [cam, setCam] = useState<{ center: Vec2; scale: number } | null>(null); // scale: x the fitted size
  const gesture = useRef<{ x: number; y: number; center: Vec2; moved: boolean; grabbed: boolean } | null>(null);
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
    const scale = Math.min(40, Math.max(0.5, cam.scale * factor));
    const k = cam.scale / scale; // keep the point under the cursor still
    const center: Vec2 = at ? [at[0] + (cam.center[0] - at[0]) * k, at[1] + (cam.center[1] - at[1]) * k] : cam.center;
    setCam({ center, scale });
  };
  const fit = () => { if (o.map) setCam({ center: mapCenter(o.map), scale: 1 }); };
  const focus = (p: Vec2, scale?: number) => setCam((c) => ({ center: p, scale: scale ?? c?.scale ?? 1 }));

  const handlers = {
    onWheel: (e: WheelEvent<HTMLCanvasElement>) => zoomBy(Math.exp(-e.deltaY * 0.0015), worldAt(e) ?? undefined),
    onPointerDown: (e: PointerEvent<HTMLCanvasElement>) => {
      e.currentTarget.setPointerCapture(e.pointerId);
      const p = worldAt(e), px = canvasPx(e);
      if (!p || !px || !cam || !view.current) return;
      const grabbed = !!o.onGrab?.(p, view.current, px);
      gesture.current = { x: e.clientX, y: e.clientY, center: cam.center, moved: false, grabbed };
    },
    onPointerMove: (e: PointerEvent<HTMLCanvasElement>) => {
      const gst = gesture.current, v = view.current;
      if (!gst && v && o.onHover) {
        const p = worldAt(e), px = canvasPx(e);
        if (p && px) o.onHover(p, v, px);
      }
      if (!gst || !v || !cam) return;
      if (gst.grabbed) {
        const p = worldAt(e);
        if (p) o.onGrabMove?.(p);
        return;
      }
      const dx = e.clientX - gst.x, dy = e.clientY - gst.y;
      if (!gst.moved && Math.hypot(dx, dy) < DRAG_PX) return;
      gst.moved = true;
      setPanning(true);
      const dpr = devicePixelRatio || 1;
      setCam({ ...cam, center: [gst.center[0] - (dx * dpr) / v.ppm, gst.center[1] + (dy * dpr) / v.ppm] });
    },
    onPointerUp: (e: PointerEvent<HTMLCanvasElement>) => {
      const gst = gesture.current;
      gesture.current = null;
      setPanning(false);
      const p = worldAt(e);
      if (!gst || !p) return;
      if (gst.grabbed) o.onGrabEnd?.(p);
      else if (!gst.moved) o.onClick?.(p);
    },
  };

  return { canvas, handlers, zoomBy, fit, focus, panning, view };
}
