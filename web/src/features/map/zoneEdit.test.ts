import { describe, expect, it } from "vitest";
import { makeView } from "./mapView";
import { gripAt, gripCursor, MIN_ZONE_M, resized, sameZone, sizeText, zoneAt } from "./zoneEdit";

const z = { id: "a", x1: 0, y1: 0, x2: 2, y2: 1 };

describe("editing a keep-out zone", () => {
  it("finds the zone under a point, the one drawn last where they overlap, either way round", () => {
    const b = { id: "b", x1: 1.5, y1: 0.5, x2: 1, y2: 3 }; // drawn from its bottom-right corner
    expect(zoneAt([z, b], [1.2, 0.8])?.id).toBe("b");
    expect(zoneAt([z, b], [0.5, 0.5])?.id).toBe("a");
    expect(zoneAt([z, b], [5, 5])).toBeNull();
  });

  it("picks the grip under the pointer, a corner before the edges beside it", () => {
    const v = makeView(400, 400, 100, [1, 0.5]); // 100 px a metre, zone centred
    const [cx, cy] = v.toCanvas(2, 1);
    expect(gripAt(z, v, [cx + 3, cy - 2], 14)?.grip).toBe("ne");
    const [mx, my] = v.toCanvas(1, 0);
    expect(gripAt(z, v, [mx, my + 5], 14)?.grip).toBe("s");
    expect(gripAt(z, v, [mx, my - 40], 14)).toBeNull(); // inside, away from every grip
  });

  it("moves only the edges a grip holds and never turns the zone inside out", () => {
    expect(resized(z, "e", [3, 9])).toEqual({ id: "a", x1: 0, y1: 0, x2: 3, y2: 1 });
    expect(resized(z, "sw", [-1, -0.5])).toEqual({ id: "a", x1: -1, y1: -0.5, x2: 2, y2: 1 });
    const squashed = resized(z, "n", [1, -4]); // dragged far below the bottom edge
    expect(squashed.y2 - squashed.y1).toBeCloseTo(MIN_ZONE_M);
  });

  it("shows the size and tells a real change from a nudge under a centimetre", () => {
    expect(sizeText(z)).toBe("2.0 × 1.0 m");
    expect(sameZone(z, { ...z, x2: 2.004 })).toBe(true);
    expect(sameZone(z, { ...z, x2: 2.03 })).toBe(false);
  });

  it("gives the resize cursor that matches the edge on screen, also on a turned map", () => {
    expect(gripCursor("n")).toBe("ns-resize");
    expect(gripCursor("ne")).toBe("nesw-resize");
    expect(gripCursor("n", Math.PI / 2)).toBe("ew-resize");
  });
});
