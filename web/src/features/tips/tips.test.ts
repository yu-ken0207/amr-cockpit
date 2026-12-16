import { describe, expect, it } from "vitest";
import { markDone, NONE_SAVED, showTour, tipNow, tourSteps, type TipContext } from "./tips";

const ctx = (c: Partial<TipContext> = {}): TipContext =>
  ({ mayRun: true, canAct: true, hasDock: true, charging: true, estop: false, moving: false, busy: false, ...c });
const toured = { ...NONE_SAVED, tour: true };

describe("first-drive tips", () => {
  it("tours first, only for someone who may drive", () => {
    expect(showTour(NONE_SAVED, ctx())).toBe(true);
    expect(showTour(NONE_SAVED, ctx({ mayRun: false }))).toBe(false);
    expect(showTour(toured, ctx())).toBe(false);
    expect(showTour({ ...NONE_SAVED, off: true }, ctx())).toBe(false);
    expect(tourSteps(false)).toEqual(["drive", "stop"]);
    expect(tipNow(NONE_SAVED, ctx())).toBeNull(); // no tips while the tour is still to come
  });

  it("then says one thing at a time, in the order a first drive needs", () => {
    expect(tipNow(toured, ctx())).toBe("depart");
    let s = markDone(toured, "depart");
    expect(tipNow(s, ctx())).toBeNull(); // on the dock again later: nothing more to say there
    expect(tipNow(s, ctx({ charging: false }))).toBe("drive");
    s = markDone(s, "drive");
    expect(tipNow(s, ctx({ charging: false }))).toBe("stop");
    s = markDone(s, "stop");
    expect(tipNow(s, ctx({ charging: false }))).toBeNull();
  });

  it("keeps quiet while someone else drives, the robot is stopped or busy, or tips are off", () => {
    for (const c of [{ canAct: false }, { estop: true }, { busy: true }, { mayRun: false }]) expect(tipNow(toured, ctx(c))).toBeNull();
    expect(tipNow({ ...toured, off: true }, ctx())).toBeNull();
  });

  it("goes straight to driving on a robot without a dock", () => {
    expect(tipNow(toured, ctx({ hasDock: false }))).toBe("drive");
  });
});
