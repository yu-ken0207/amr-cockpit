import { describe, expect, it } from "vitest";
import { netLine, netState, videoDelay } from "./net";

const t = (key: string, p?: Record<string, string | number>) => `${key}${p ? JSON.stringify(p) : ""}`;
const good = { connected: true, rtt: 20, fps: 10, frameMs: 30, hasCamera: true };

describe("the link line", () => {
  it("says nothing while the video is quick", () => {
    expect(videoDelay(30, 20)).toBe(40);
    expect(netState(good).slow).toBe(false);
  });

  it("says the delay in seconds once it is over 0.3 s", () => {
    const n = netLine({ ...good, frameMs: 480, rtt: 40 }, t);
    expect(n.slow).toBe(true);
    expect(n.text).toBe('net.slow{"s":"0.5"}');
  });

  it("says the frame rate when the frames are few but not late", () => {
    expect(netLine({ ...good, fps: 3 }, t).text).toBe('net.slowFps{"fps":3}');
  });

  it("says only that the link is slow when the round trip is long and the frames are fine", () => {
    expect(netLine({ ...good, rtt: 250, frameMs: 10 }, t).text).toBe("net.slowLink");
  });
});
