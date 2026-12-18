import { describe, expect, it } from "vitest";
import type { CameraInfo } from "../../api/protocol";
import { MAX_AHEAD, MAX_TURN, parts, strips, Turns, VideoStats } from "./frames";

const PINHOLE: CameraInfo = { width: 1280, height: 720, K: [500, 0, 640, 0, 500, 360, 0, 0, 1], D: [0, 0, 0, 0, 0] };
const enc = (s: string) => new TextEncoder().encode(s);

function part(jpg: number[], taken?: number): Uint8Array {
  const head = `--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpg.length}\r\n`
    + (taken === undefined ? "" : `X-Taken: ${taken.toFixed(3)}\r\n`) + "\r\n";
  return new Uint8Array([...enc(head), ...jpg, 13, 10]);
}

describe("reading a camera stream", () => {
  it("cuts parts by their length, even when a frame holds the header's bytes", () => {
    const tricky = [255, 216, 13, 10, 13, 10, 1, 2, 255, 217]; // \r\n\r\n inside the image
    const both = new Uint8Array([...part(tricky, 100.25), ...part([255, 216, 9, 255, 217], 100.375)]);
    const { found, rest } = parts(both);
    expect(found.map((f) => [...f.jpg])).toEqual([tricky, [255, 216, 9, 255, 217]]);
    expect(found.map((f) => f.taken)).toEqual([100.25, 100.375]);
    expect([...rest]).toEqual([13, 10]);
  });

  it("waits for the rest of a frame that has not all arrived", () => {
    const whole = part([255, 216, 1, 2, 3, 4, 255, 217], 5);
    const first = parts(whole.subarray(0, whole.length - 6));
    expect(first.found).toEqual([]);
    const second = parts(new Uint8Array([...first.rest, ...whole.subarray(whole.length - 6)]));
    expect(second.found).toHaveLength(1);
  });

  it("has no time for a frame from a server that does not say", () => {
    expect(Number.isNaN(parts(part([255, 216, 255, 217])).found[0]!.taken)).toBe(true);
  });

  it("reads a paced stream's frame number, to say back", () => {
    const head = "--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 2\r\nX-Taken: 1.000\r\nX-Frame: 17\r\n\r\n";
    expect(parts(new Uint8Array([...enc(head), 1, 2])).found[0]!.n).toBe(17);
    expect(parts(part([1, 2], 1)).found[0]!.n).toBe(0); // not paced
  });
});

describe("how the video is doing on this page", () => {
  it("says how old the newest frame is now, held-up frames included, and how many came", () => {
    const v = new VideoStats();
    expect(v.age("front", 100)).toBeNull();
    for (let i = 0; i < 10; i++) v.note("front", 90 + i * 0.1, 1000 + i * 200); // five a second
    expect(v.age("front", 91.2)).toBeCloseTo(300); // taken at 90.9
    expect(v.age("front", 95)).toBeCloseTo(4100); // nothing since: older and older
    expect(v.age("front", NaN)).toBeNull(); // no server clock yet
    expect(v.fps("front", 2800)).toBe(5);
    expect(v.fps("front", 6000)).toBe(0);
    v.forget("front");
    expect(v.fps("front", 2800)).toBeNull();
  });
});

describe("how far the robot turned since a frame", () => {
  it("adds up the odometry's turn rate between state messages", () => {
    const t = new Turns();
    for (let i = 0; i <= 10; i++) t.add(100 + i * 0.1, 0.5, 1000 + i * 100); // turning left at 0.5 rad/s for a second
    expect(t.since(100.8, 2000)).toBeCloseTo(0.1, 6); // 0.2 s before the last message
    expect(t.since(100.85, 2000)).toBeCloseTo(0.075, 6); // between two messages
    expect(t.since(101.0, 2100)).toBeCloseTo(0.05, 6); // and on, at the last rate, until now
  });

  it("carries the last rate on for a short while only", () => {
    const t = new Turns();
    t.add(10, 1.0, 0);
    expect(t.since(10, 100)).toBeCloseTo(0.1, 6);
    expect(t.since(10, 5000)).toBeCloseTo(MAX_AHEAD, 6); // state messages stopped: not on and on
    expect(t.since(10, 0, 0.05)).toBeCloseTo(0.05, 6); // the lead for messages on their way
  });

  it("makes up for a limited turn, and for none without a time or messages", () => {
    const t = new Turns();
    expect(t.since(5, 0)).toBe(0);
    for (let i = 0; i <= 30; i++) t.add(i * 0.1, -1.2, i * 100);
    expect(t.since(0.5, 3000)).toBe(-MAX_TURN);
    expect(t.since(NaN, 3000)).toBe(0);
  });

  it("starts over when the server's clock goes back (a restart)", () => {
    const t = new Turns();
    t.add(1000, 1.0, 0);
    t.add(1000.1, 1.0, 100);
    t.add(500, 0, 200);
    expect(t.since(400, 200)).toBe(0);
  });
});

describe("turning a frame", () => {
  it("leaves a frame as it is without a turn", () => {
    const s = strips(PINHOLE, 0, 8);
    expect(s).toHaveLength(8);
    for (const [sa, sb, a, b] of s) {
      expect(sa).toBeCloseTo(a, 6);
      expect(sb).toBeCloseTo(b, 6);
    }
  });

  it("shows straight ahead now what was off to the side then", () => {
    const turn = 0.2; // turned left since: the thing now ahead was to the left in the frame
    const s = strips(PINHOLE, turn, 40);
    const centre = s.find(([, , a, b]) => a <= 640 && b > 640)!;
    const [sa, sb, a, b] = centre;
    const src = sa + ((640 - a) / (b - a)) * (sb - sa);
    expect(src).toBeCloseTo(640 - 500 * Math.tan(turn), 0);
    // what shows at the left edge now was outside the frame: left as background
    const first = s[0]!;
    expect(first[0]).toBeCloseTo(0, 6);
    expect(Math.abs(first[2] - (640 + 500 * Math.tan(Math.atan(-640 / 500) + turn)))).toBeLessThan(2);
    // the right edge still shows the frame, from further in
    const last = s[s.length - 1]!;
    expect(last[3]).toBeCloseTo(1280, 6);
    expect(last[1]).toBeCloseTo(640 + 500 * Math.tan(Math.atan(640 / 500) - turn), 6);
  });

  it("goes the other way for a turn to the right", () => {
    const left = strips(PINHOLE, 0.1, 10), right = strips(PINHOLE, -0.1, 10);
    expect(left[0]![2]).toBeGreaterThan(0);
    expect(left[left.length - 1]![3]).toBeCloseTo(1280, 6);
    expect(right[0]![2]).toBeCloseTo(0, 6);
    expect(right[right.length - 1]![3]).toBeLessThan(1280);
  });
});
