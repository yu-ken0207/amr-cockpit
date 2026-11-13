import { describe, expect, it } from "vitest";
import type { PatrolRun } from "../../api/protocol";
import { cellOf } from "./history";

const run = {
  id: "r", route: "office", stops: [
    { id: "a", name: "Printer", x: 0, y: 0, note: "", state: "reached", photos: ["01-stop-front.jpg"] },
    { id: "b", name: "Desks", x: 10, y: 0, note: "", state: "skipped", photos: ["02-ahead-front.jpg"] },
  ],
  annotations: [
    { target: "a", verdict: "abnormal", note: "a box on the floor", event: "new_object" },
    { target: "a", verdict: "normal", note: "on a second look, nothing", event: null },
  ],
  changes: [
    { x: 1, y: 1, normal: false }, { x: 2, y: 0, normal: true }, { x: 9, y: 0.5, normal: false },
  ],
} as unknown as PatrolRun;

describe("a stop in a run, for the history", () => {
  it("takes the last verdict and counts the changes near it that are not marked normal", () => {
    const a = cellOf(run, "a");
    expect(a.photo).toBe("01-stop-front.jpg");
    expect(a.verdict).toEqual({ abnormal: false, unclear: false, note: "on a second look, nothing", event: null });
    expect(a.changes).toBe(1);
  });
  it("shows what was ahead of a stop it could not reach", () => {
    const b = cellOf(run, "b");
    expect(b.stop?.state).toBe("skipped");
    expect(b.photo).toBe("02-ahead-front.jpg");
    expect(b.verdict).toBeNull();
    expect(b.changes).toBe(1);
  });
  it("has nothing for a stop the run did not have", () => {
    expect(cellOf(run, "z")).toMatchObject({ stop: undefined, photo: null, changes: 0 });
  });
});
