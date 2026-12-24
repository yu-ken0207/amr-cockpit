/**
 * Camera frames read one by one from the server's stream (fetch, not <img>) and drawn on a canvas, turned to make
 * up for the robot's turn since each was taken.
 *
 * A frame is a tenth of a second old or more by the time it shows (taking, encoding, sending, decoding); while the
 * robot turns, the picture lags the steering by that much. The server says when each frame was taken (X-Taken),
 * on the clock of the state messages' `at`, and state messages carry the odometry's turn rate, so the page knows
 * how far the robot has turned since. Turning a camera by d moves what it sees at angle a from the optical axis to
 * a + d: the frame is redrawn that way in vertical strips. Left out: driving forward in that time (it changes the
 * view far less), the lens distortion, and that things a turn brings in from the side also show a little smaller
 * (scaling the strips for that leaves uneven gaps along the top and bottom, which look worse than the error).
 */
import type { CameraInfo } from "../../api/protocol";

export interface Frame {
  bitmap: ImageBitmap;
  taken: number; // when the camera took it, server clock (unix s); NaN if the server did not say
}

export const MAX_TURN = 0.35; // rad: never make up for more turn than this
export const MAX_AHEAD = 0.25; // s: how far past the last state message its turn rate is carried
const HISTORY_S = 3;
const STRIPS = 40;
const BACKGROUND = "#0b0b0d";
const HEADER_END = [13, 10, 13, 10];

function find(buf: Uint8Array, seq: number[]): number {
  outer: for (let i = 0; i <= buf.length - seq.length; i++) {
    for (let k = 0; k < seq.length; k++) if (buf[i + k] !== seq[k]) continue outer;
    return i;
  }
  return -1;
}

/** The complete parts at the start of a multipart stream's bytes (each says its Content-Length), and the rest.
 *  `n`: the frame's number in a paced stream (X-Frame), to say back; 0 when it has none. */
export function parts(buf: Uint8Array): { found: { jpg: Uint8Array; taken: number; n: number }[]; rest: Uint8Array } {
  const found: { jpg: Uint8Array; taken: number; n: number }[] = [];
  for (;;) {
    const end = find(buf, HEADER_END);
    if (end < 0) break;
    const head = new TextDecoder().decode(buf.subarray(0, end));
    const length = /content-length:\s*(\d+)/i.exec(head);
    if (!length) { buf = buf.subarray(end + 4); continue; }
    const start = end + 4, n = Number(length[1]);
    if (buf.length < start + n) break;
    const taken = /x-taken:\s*([\d.]+)/i.exec(head);
    const frame = /x-frame:\s*(\d+)/i.exec(head);
    found.push({ jpg: buf.slice(start, start + n), taken: taken ? Number(taken[1]) : NaN, n: frame ? Number(frame[1]) : 0 });
    buf = buf.subarray(start + n);
  }
  return { found, rest: buf };
}

/** Read a camera stream until the returned function is called; it reconnects when the stream drops. `seen(stream,
 *  n)`: says which frames got here, so the server sends no faster than they get through (pacing.py on the server). */
export function openFrames(url: string, onFrame: (f: Frame) => void, seen?: (stream: string, n: number) => void): () => void {
  let stopped = false, made = 0, shown = 0;
  const ctl = new AbortController();
  void (async () => {
    while (!stopped) {
      let pause = 1000;
      const stream = Math.random().toString(36).slice(2, 12); // a new one each connection: its frames count from 1
      try {
        const res = await fetch(seen ? `${url}&pace=${stream}` : url, { signal: ctl.signal, cache: "no-store" });
        if (!res.ok || !res.body) pause = 3000; // signed out, say: the page restarts streams after signing in
        else {
          const reader = res.body.getReader();
          let buf = new Uint8Array(0);
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            const joined = new Uint8Array(buf.length + value.length);
            joined.set(buf);
            joined.set(value, buf.length);
            const { found, rest } = parts(joined);
            buf = rest;
            const last = found[found.length - 1]?.n;
            if (seen && last) seen(stream, last); // it has come, before it is decoded: the next may go
            for (const { jpg, taken } of found) {
              const n = ++made;
              createImageBitmap(new Blob([jpg], { type: "image/jpeg" })).then((bitmap) => {
                if (stopped || n < shown) { bitmap.close(); return; } // a later frame got there first
                shown = n;
                onFrame({ bitmap, taken });
              }, () => { /* a frame that does not decode: the next one comes */ });
            }
          }
        }
      } catch { /* dropped or stopped */ }
      if (!stopped) await new Promise((r) => setTimeout(r, pause));
    }
  })();
  return () => { stopped = true; ctl.abort(); };
}

/** A camera's last picture, however old; null when there is none. */
export async function fetchStill(url: string): Promise<Frame | null> {
  try {
    const r = await fetch(url);
    if (!r.ok) return null;
    return { bitmap: await createImageBitmap(await r.blob()), taken: Number(r.headers.get("X-Taken") ?? NaN) };
  } catch { return null; }
}

/** The robot's turn from the odometry in state messages: yaw added up (rad, left positive) by server time. */
export class Turns {
  private h: [number, number][] = [];
  private w = 0;
  private arrived = 0; // page time (ms) the last message arrived

  add(at: number, w: number, arrived: number): void {
    const last = this.h[this.h.length - 1];
    if (last && at <= last[0]) {
      if (at > last[0] - 1) return; // nothing new
      this.h = []; // the server's clock went back: start over
    }
    const prev = this.h[this.h.length - 1];
    this.h.push([at, prev ? prev[1] + ((this.w + w) / 2) * Math.min(at - prev[0], 0.5) : 0]);
    while (this.h.length > 2 && this.h[0]![0] < at - HISTORY_S) this.h.shift();
    this.w = w;
    this.arrived = arrived;
  }

  private yaw(t: number): number {
    const h = this.h, last = h[h.length - 1]!;
    if (t >= last[0]) return last[1] + this.w * Math.min(t - last[0], MAX_AHEAD);
    for (let i = h.length - 1; i > 0; i--) {
      const [t0, y0] = h[i - 1]!;
      if (t >= t0) {
        const [t1, y1] = h[i]!;
        return y0 + ((t - t0) / (t1 - t0)) * (y1 - y0);
      }
    }
    return h[0]![1];
  }

  /** Server time (unix s) at page time `now` (ms), by the last state message: NaN before the first. */
  serverTime(now: number): number {
    const last = this.h[this.h.length - 1];
    return last ? last[0] + (now - this.arrived) / 1000 : NaN;
  }

  /** How far the robot has turned (rad, left positive, at most MAX_TURN) from server time `taken` to page time
   *  `now` (ms); `lead` (s) for how long state messages take to arrive. */
  since(taken: number, now: number, lead = 0): number {
    if (!this.h.length || !Number.isFinite(taken)) return 0;
    const last = this.h[this.h.length - 1]!;
    const ahead = Math.min(Math.max(0, (now - this.arrived) / 1000 + lead), MAX_AHEAD);
    const d = last[1] + this.w * ahead - this.yaw(taken);
    return Math.max(-MAX_TURN, Math.min(MAX_TURN, d));
  }
}

/** One robot per page. */
export const robotTurns = new Turns();

/** How old the newest frame of each camera is on this page, and how many came in the last two seconds: what the
 *  link line says, rather than how old frames were when they reached the server. */
export class VideoStats {
  private last: Record<string, { taken: number; times: number[] }> = {};

  /** A frame of camera `id`, taken at server time `taken`, came at page time `now` (ms). */
  note(id: string, taken: number, now: number): void {
    const c = (this.last[id] ??= { taken: NaN, times: [] });
    c.taken = taken;
    c.times.push(now);
    while (c.times.length && c.times[0]! < now - 2000) c.times.shift();
  }

  /** The newest frame's age (ms) at page time `now`, by the server time then; null before a frame or a clock. */
  age(id: string, serverNow: number): number | null {
    const c = this.last[id];
    return c && Number.isFinite(c.taken) && Number.isFinite(serverNow) ? Math.max(0, (serverNow - c.taken) * 1000) : null;
  }

  /** Frames a second over the last two seconds; null before any. */
  fps(id: string, now: number): number | null {
    const c = this.last[id];
    if (!c) return null;
    return Math.round(c.times.filter((t) => t >= now - 2000).length / 2);
  }

  forget(id: string): void { delete this.last[id]; }
}

export const videoStats = new VideoStats();

/**
 * Read a camera over WebRTC until the returned function is called; `onFail` when it cannot (no answer, the
 * connection fails, or no frame within 8 s), so the caller can use the MJPEG stream instead. A video frame does
 * not say when it was taken: `takenOf` works it out from when it arrived (page time, ms). `iceServers`: the
 * server's STUN and TURN servers, to get across routers.
 */
export function openWebRTC(url: string, onFrame: (f: Frame) => void, takenOf: (arrived: number) => number,
                           onFail: () => void, iceServers: RTCIceServer[] = []): () => void {
  let stopped = false, got = false;
  const pc = new RTCPeerConnection({ iceServers });
  pc.addTransceiver("video", { direction: "recvonly" });
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  const close = () => { stopped = true; clearTimeout(timer); pc.close(); video.srcObject = null; };
  const fail = () => { if (!stopped) { close(); onFail(); } };
  const timer = setTimeout(() => { if (!got) fail(); }, 8000);
  if (!("requestVideoFrameCallback" in video)) { setTimeout(fail, 0); return close; }
  pc.ontrack = (e) => {
    video.srcObject = e.streams[0] ?? new MediaStream([e.track]);
    void video.play().catch(() => { /* muted: allowed */ });
  };
  pc.onconnectionstatechange = () => { if (pc.connectionState === "failed") fail(); };
  const each = (_now: number, meta: VideoFrameCallbackMetadata) => {
    if (stopped) return;
    got = true;
    const arrived = meta.receiveTime ?? performance.now();
    createImageBitmap(video).then((bitmap) => {
      if (stopped) bitmap.close(); else onFrame({ bitmap, taken: takenOf(arrived) });
    }, () => { /* between frames: the next one comes */ });
    video.requestVideoFrameCallback(each);
  };
  video.requestVideoFrameCallback(each);
  void (async () => {
    await pc.setLocalDescription(await pc.createOffer());
    await new Promise<void>((done) => { // the whole offer at once: the server takes no trickled candidates
      if (pc.iceGatheringState === "complete") { done(); return; }
      pc.onicegatheringstatechange = () => { if (pc.iceGatheringState === "complete") done(); };
      setTimeout(done, iceServers.length ? 3000 : 2000); // asking a STUN or TURN server takes a moment
    });
    const res = await fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sdp: pc.localDescription!.sdp, type: "offer" }),
    });
    if (!res.ok) throw new Error(`answer ${res.status}`);
    if (!stopped) await pc.setRemoteDescription((await res.json()) as RTCSessionDescriptionInit);
  })().catch(fail);
  return close;
}

/** Vertical strips of a frame turned by `turn` (rad, left positive), in image pixels: [left, right] in the frame
 *  and [left, right] where they show now. */
export function strips(info: CameraInfo, turn: number, n = STRIPS): [number, number, number, number][] {
  const iw = info.width;
  const [fx = iw / 2, , cx = iw / 2] = info.K;
  const angle = (u: number) => Math.atan((u - cx) / fx);
  const out: [number, number, number, number][] = [];
  for (let j = 0; j < n; j++) {
    let a = (j * iw) / n, b = ((j + 1) * iw) / n; // where it shows now
    const ta = angle(a) - turn, tb = angle(b) - turn; // where those columns were seen then
    if (Math.abs(ta) > 1.4 || Math.abs(tb) > 1.4) continue;
    let sa = cx + fx * Math.tan(ta), sb = cx + fx * Math.tan(tb);
    if (sb <= 0 || sa >= iw) continue; // not in the frame: shows as background
    if (sa < 0) { a += ((0 - sa) / (sb - sa)) * (b - a); sa = 0; }
    if (sb > iw) { b -= ((sb - iw) / (sb - sa)) * (b - a); sb = iw; }
    out.push([sa, sb, a, b]);
  }
  return out;
}

/** Draw a frame filling a W x H canvas as object-fit: cover does (where `coverTransform` puts things), turned
 *  by `turn` rad; without camera info, untouched. */
export function drawFrame(g: CanvasRenderingContext2D, bitmap: ImageBitmap, info: CameraInfo | undefined,
                          W: number, H: number, turn: number): void {
  const iw = info?.width ?? bitmap.width, ih = info?.height ?? bitmap.height;
  const s = Math.max(W / iw, H / ih), ox = (W - iw * s) / 2, oy = (H - ih * s) / 2;
  g.fillStyle = BACKGROUND;
  g.fillRect(0, 0, W, H);
  if (!info || Math.abs(turn) < 1e-3) {
    g.drawImage(bitmap, ox, oy, iw * s, ih * s);
    return;
  }
  const kx = bitmap.width / iw, ky = bitmap.height / ih; // the stream may be smaller than the calibration
  const column = (sa: number, sb: number, x0: number, x1: number) =>
    g.drawImage(bitmap, sa * kx, 0, (sb - sa) * kx, ih * ky, x0, oy, x1 - x0, ih * s);
  let left = Infinity, right = -Infinity;
  for (const [sa, sb, a, b] of strips(info, turn)) {
    const x0 = Math.floor(ox + a * s), x1 = Math.ceil(ox + b * s); // whole pixels: no seams between strips
    column(sa, sb, x0, x1);
    left = Math.min(left, x0);
    right = Math.max(right, x1);
  }
  if (left > right) return;
  // What the camera had not seen yet, on the side it turned to: its edge drawn out and darkened, not a hard cut.
  const gap = (from: number, to: number, edge: number, outer: number) => {
    column(edge, edge + 1, from, to);
    const fade = g.createLinearGradient(outer, 0, outer === from ? to : from, 0);
    fade.addColorStop(0, "rgba(11, 11, 13, 0.9)");
    fade.addColorStop(1, "rgba(11, 11, 13, 0.3)");
    g.fillStyle = fade;
    g.fillRect(from, 0, to - from, H);
  };
  const lo = Math.max(0, Math.floor(ox)), hi = Math.min(W, Math.ceil(ox + iw * s));
  if (left > lo) gap(lo, left, 0, lo);
  if (right < hi) gap(right, hi, iw - 1, hi);
}

export function clear(g: CanvasRenderingContext2D, W: number, H: number): void {
  g.fillStyle = BACKGROUND;
  g.fillRect(0, 0, W, H);
}
