import { useSyncExternalStore } from "react";

/** How camera video comes to this browser: MJPEG (every frame a JPEG) or WebRTC (video, far less bandwidth). */
export type Transport = "mjpeg" | "webrtc";

const KEY = "amr_cockpit_video";
const listeners = new Set<() => void>();
let current: Transport = (() => {
  try { return localStorage.getItem(KEY) === "webrtc" ? "webrtc" : "mjpeg"; } catch { return "mjpeg"; }
})();

export function setTransport(t: Transport): void {
  current = t;
  try { localStorage.setItem(KEY, t); } catch { /* storage blocked: for this visit only */ }
  listeners.forEach((cb) => cb());
}

export function useTransport(): Transport {
  return useSyncExternalStore((cb) => { listeners.add(cb); return () => listeners.delete(cb); }, () => current);
}
