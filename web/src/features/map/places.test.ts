import { expect, test } from "vitest";
import type { Location } from "../../api/protocol";
import { gripOf, placeAt } from "./places";

const view = { toCanvas: (x: number, y: number): [number, number] => [x * 100, -y * 100] }; // 50 css px a metre at dpr 2
const at = (id: string, x: number, y: number, name = id): Location => ({ id, name, x, y, theta: 0 });

test("a tap on a place's mark or name picks it, one beside it does not", () => {
  const places = [at("home", 0, 0), at("a", 2, 0, "印表機"), at("b", 3, 0, "Door")];
  expect(placeAt(view, [2, 0.2], places, 2)?.id).toBe("a");
  expect(placeAt(view, [2.6, 0.2], places, 2)?.id).toBe("a"); // its name
  expect(placeAt(view, [2.95, 0.2], places, 2)?.id).toBe("b"); // the mark of one before the name of another
  expect(placeAt(view, [2, -1], places, 2)).toBeNull();
  expect(placeAt(view, [0, 0], places, 2)).toBeNull(); // the dock
});

test("the place being changed is taken by its mark to move it, by its arrow to turn it", () => {
  const v = { ...view, rot: 0 }, l = at("a", 2, 0);
  expect(gripOf(v, [2, 0.1], l, 2)).toBe("move");
  expect(gripOf(v, [2.92, 0.18], l, 2)).toBe("turn"); // 46 css px along +x
  expect(gripOf(v, [2, 1.1], { ...l, theta: Math.PI / 2 }, 2)).toBe("turn");
  expect(gripOf(v, [2, -1], l, 2)).toBeNull();
});
