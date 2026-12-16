import { describe, expect, it } from "vitest";
import type { DriveFrame, DriveSample } from "../../api/protocol";
import { arrows, frameAt, heldSpans, mss, pathView, poseAt, sampleAt } from "./drives";

const s = (t: number, extra: Partial<DriveSample> = {}): DriveSample =>
  ({ t, pose: [t, 0, 0], keys: "", push: [1, 1], top: [0.2, 0.4], sent: [0, 0], odom: null, scale: 1, note: null, estop: false, ...extra }) as DriveSample;

describe("drive replay", () => {
  const samples = [s(10), s(10.2), s(10.4), s(10.6)];

  it("finds the sample in force", () => {
    expect(sampleAt(samples, 9)?.t).toBe(10);
    expect(sampleAt(samples, 10.3)?.t).toBe(10.2);
    expect(sampleAt(samples, 99)?.t).toBe(10.6);
    expect(sampleAt([], 1)).toBeNull();
  });

  it("puts the robot between samples", () => {
    expect(poseAt(samples, 10.1)![0]).toBeCloseTo(10.1);
    expect(poseAt(samples, 20)![0]).toBe(10.6);
  });

  it("shows a camera's last frame, unless it is stale", () => {
    const frames: DriveFrame[] = [
      { t: 10, camera: "front", photo: "front-1.jpg" }, { t: 10.1, camera: "back", photo: "back-2.jpg" },
      { t: 10.5, camera: "front", photo: "front-3.jpg" },
    ];
    expect(frameAt(frames, "front", 10.4)?.photo).toBe("front-1.jpg");
    expect(frameAt(frames, "front", 10.5)?.photo).toBe("front-3.jpg");
    expect(frameAt(frames, "back", 13)).toBeNull();
    expect(frameAt(frames, "front", 9)).toBeNull();
  });

  it("finds where the safety limits held the robot back", () => {
    const held = heldSpans([s(1), s(2, { scale: 0.5 }), s(3, { scale: 0, note: "obstacle" }), s(4), s(5, { note: "lidar_stale" })]);
    expect(held).toEqual([{ from: 2, to: 3, note: "obstacle" }, { from: 5, to: 5, note: "lidar_stale" }]);
    expect(heldSpans([s(1, { estop: true, note: "estop_active", scale: 0 })])).toEqual([]);
  });

  it("looks at the path, closer for a short one", () => {
    expect(pathView([[1, 1], [3, 1]], 40, 20)).toEqual({ center: [2, 1], scale: 20 / 6 });
    expect(pathView([[0, 0], [100, 0]], 40, 20)!.scale).toBe(1);
    expect(pathView([], 40, 20)).toBeNull();
  });

  it("writes keys and times", () => {
    expect(arrows("ul")).toBe("↑ ←");
    expect(mss(125.7)).toBe("2:05");
  });
});
