import { expect, test } from "vitest";
import { whenShort } from "./when";

test("today is the time alone, then tomorrow, then the date", () => {
  const now = new Date(2026, 11, 31, 11, 0);
  const at = (day: number, h: number) => +new Date(2026, 11, day, h, 5) / 1000;
  expect(whenShort(at(31, 22), "tomorrow", "en", now)).toBe("22:05");
  expect(whenShort(at(32, 9), "tomorrow", "en", now)).toBe("tomorrow 09:05");
  expect(whenShort(at(34, 9), "tomorrow", "en", now)).toBe("1/3 09:05");
});
