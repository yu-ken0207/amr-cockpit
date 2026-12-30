import { describe, expect, it } from "vitest";
import type { PatrolChange, PatrolRun, PatrolSeen } from "../../api/protocol";
import { pairOfChange, pairOfTarget, placed, runTime } from "./compare";

const change = { id: "c1", kind: "gone", photo: "n.jpg", ref_run: "r0", ref_photo: "b.jpg", box: [1, 2, 3, 4], ref_box: [160, 90, 320, 180] } as unknown as PatrolChange;
const seen = (id: string, over: object) => ({ id, stop: "s1", photo: `${id}.jpg`, ref_run: "r0", ref_photo: `${id}.jpg`, matters: false, said: null,
  things: [{ name: "Box", what: "new", box: [0.1, 0.2, 0.3, 0.4] }, { name: "Bin", what: "gone", box: [0, 0, 0.1, 0.1] }], ...over }) as unknown as PatrolSeen;

describe("the photos side by side", () => {
  it("puts a box by shares at once and one in pixels once the photo is there", () => {
    expect(placed({ on: "now", name: "", box: [0.1, 0.2, 0.3, 0.4] }, null)).toEqual({ left: "10.00%", top: "20.00%", width: "20.00%", height: "20.00%" });
    const px = pairOfChange("r1", change, "Gone")!.marks[0]!;
    expect(placed(px, null)).toBeNull();
    expect(placed(px, { w: 640, h: 360 })).toEqual({ left: "25.00%", top: "25.00%", width: "25.00%", height: "25.00%" });
  });
  it("marks what is gone on the earlier photo", () => {
    expect(pairOfChange("r1", change, "Gone")!.marks[0]!.on).toBe("before");
    expect(pairOfChange("r1", { ...change, ref_photo: null }, "Gone")).toBeNull();
  });
  it("finds an incident's photos: the one that matters, not one said to be normal", () => {
    const run = { id: "r1", changes: [change], seen: [seen("a", { said: "normal", matters: true }), seen("b", {}), seen("c", { matters: true })] } as unknown as PatrolRun;
    const pair = pairOfTarget(run, "s1", () => "", (n) => `${n} gone`)!;
    expect(pair.now.photo).toBe("c.jpg");
    expect(pair.marks.map((m) => [m.on, m.name])).toEqual([["now", "Box"], ["before", "Bin gone"]]);
    expect(pairOfTarget(run, "c1", () => "x", (n) => n)!.marks[0]!.name).toBe("x");
    expect(pairOfTarget(run, "other", () => "x", (n) => n)).toBeNull();
  });
  it("reads a run's time from its id", () => {
    expect(runTime("20261125-060003")).toBe("11/25 06:00");
    expect(runTime("x")).toBe("");
  });
});
