import { describe, expect, it } from "vitest";
import { untilOf } from "./guard";

const at = (s: string) => new Date(s);

describe("how long a guard lasts", () => {
  it("counts minutes from now", () => {
    expect(untilOf("30m", at("2026-12-03T21:10:00"))).toBe(at("2026-12-03T21:40:00").getTime() / 1000);
    expect(untilOf("1h", at("2026-12-03T21:10:00"))).toBe(at("2026-12-03T22:10:00").getTime() / 1000);
  });

  it("goes on to the next 06:00, the same night or the next", () => {
    expect(untilOf("morning", at("2026-12-03T21:10:00"))).toBe(at("2026-12-04T06:00:00").getTime() / 1000);
    expect(untilOf("morning", at("2026-12-04T02:30:00"))).toBe(at("2026-12-04T06:00:00").getTime() / 1000);
  });

  it("has no end until Stop", () => {
    expect(untilOf("stop", at("2026-12-03T21:10:00"))).toBeNull();
  });
});
