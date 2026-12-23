import { useEffect, useRef } from "react";
import { clear, drawFrame, type Frame } from "./frames";

/** A camera's latest frame, filling its box; `latest()` is asked every screen refresh and drawn when it is a new one. */
export function CameraView({ latest, className }: { latest: () => Frame | undefined; className?: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const ask = useRef(latest);
  ask.current = latest;
  useEffect(() => {
    let raf = 0, drawn: Frame | undefined | null = null;
    const tick = () => {
      raf = requestAnimationFrame(tick);
      const c = canvas.current, g = c?.getContext("2d", { alpha: false });
      if (!c || !g) return;
      const dpr = devicePixelRatio || 1, W = Math.round(c.clientWidth * dpr), H = Math.round(c.clientHeight * dpr);
      const f = ask.current();
      if (f === drawn && c.width === W && c.height === H) return;
      if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
      drawn = f;
      if (f) drawFrame(g, f.bitmap, undefined, W, H, 0);
      else clear(g, W, H);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);
  return <canvas ref={canvas} className={className} />;
}
