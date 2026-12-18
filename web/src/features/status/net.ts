import type { UiKey } from "../../i18n";

type T = (key: UiKey, params?: Record<string, string | number>) => string;

export interface NetInput {
  connected: boolean;
  rtt: number | null; // ms, the WebSocket's round trip
  fps: number; // frames a second of the first camera
  frameMs: number | null | undefined; // how old its frames are when they reach the server
  ageMs?: number | null; // how old its newest frame on this page is: when known, the delay
  hasCamera: boolean;
}

export const LATE_MS = 1000; // past this the delay shows in red

/** Video delay, to the nearest 10 ms: how old the newest frame on this page is, when known (frames held up on the
 *  way count); else how old frames are when they reach the server plus the way here. The decode is not included. */
export function videoDelay(frameMs: number | null | undefined, rtt: number | null, ageMs?: number | null): number | null {
  if (ageMs != null) return Math.round(ageMs / 10) * 10;
  return frameMs == null || rtt == null ? null : Math.round((frameMs + rtt / 2) / 10) * 10;
}

/** Whether the link is slow enough to say so, and what to say: the delay in seconds, or the frame rate. */
export function netState(n: NetInput): { slow: boolean; delay: number | null } {
  const delay = videoDelay(n.frameMs, n.rtt, n.ageMs);
  const slow = (delay != null && delay > 300) || (n.rtt != null && n.rtt > 200) || (n.connected && n.hasCamera && n.fps < 5);
  return { slow, delay };
}

export function netLine(n: NetInput, t: T): { slow: boolean; late: boolean; text: string; detail: string } {
  const { slow, delay } = netState(n);
  const text = delay != null && delay > 300 ? t("net.slow", { s: (delay / 1000).toFixed(1) })
    : n.connected && n.hasCamera && n.fps < 5 ? t("net.slowFps", { fps: n.fps }) : t("net.slowLink");
  const detail = t("net.hint", { delay: delay == null ? "--" : `${delay} ms`, fps: n.fps, rtt: n.rtt == null ? "--" : `${n.rtt} ms` });
  return { slow, late: delay != null && delay > LATE_MS, text, detail };
}
