import { expect, test } from "vitest";
import type { Location } from "../../api/protocol";
import { placeAt } from "./places";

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
