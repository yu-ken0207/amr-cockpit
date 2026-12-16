import { describe, expect, it } from "vitest";
import { moved, readPad } from "./pad";

const pad = (pressed: number[], axes: number[]) => ({
  buttons: Array.from({ length: 16 }, (_, i) => ({ pressed: pressed.includes(i) })), axes,
});

describe("gamepad", () => {
  it("drives only while LB is held, with the left stick forward and the right one steering", () => {
    expect(readPad(pad([], [0, -1, 0.5, 0]))).toEqual({ held: false, slow: false, stop: false, stick: [0.5, 1] });
    expect(readPad(pad([4, 5], [0, 0.4, -1, 0])).held).toBe(true);
    expect(readPad(pad([4, 5], [0, 0.4, -1, 0])).stick).toEqual([-1, -0.4]);
    expect(readPad(pad([1], [])).stop).toBe(true);
  });

  it("copes with a pad that has fewer sticks or buttons, and keeps values in range", () => {
    expect(readPad({ buttons: [], axes: [0, -3] })).toEqual({ held: false, slow: false, stop: false, stick: [0, 1] });
  });

  it("sends again only when the stick moved", () => {
    expect(moved([0, 0.5], [0.01, 0.51])).toBe(false);
    expect(moved([0, 0.5], [0, 0.6])).toBe(true);
  });
});
