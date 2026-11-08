import { describe, expect, it } from "vitest";
import type { Pose } from "../api/protocol";
import { PoseSmoother } from "./poseSmoother";

const STILL = { v: 0, w: 0 };
const deg = (d: number) => (d * Math.PI) / 180;

/** Feed the smoother at 10 Hz like the state messages, drawing at 60 fps in between; returns every drawn pose. */
function run(p: PoseSmoother, seconds: number, raw: (t: number) => Pose, odom: { v: number; w: number }, t0 = 0) {
  const drawn: Pose[] = [];
  for (let ms = t0; ms <= t0 + seconds * 1000; ms += 1000 / 60) {
    const tick = Math.floor(ms / 100) * 100; // latest 10 Hz update
    drawn.push([...p.step(ms, raw(tick / 1000), odom)] as Pose);
  }
  return drawn;
}

describe("PoseSmoother", () => {
  it("keeps a standing robot still although its estimate jitters", () => {
    const p = new PoseSmoother();
    // what a docked Kachaka reported: about ±1.5 cm and ±1° of noise
    const noisy = (t: number): Pose => [1 + 0.015 * Math.sin(t * 37), 2 + 0.015 * Math.cos(t * 23), deg(1) * Math.sin(t * 29)];
    const drawn = run(p, 5, noisy, STILL);
    const xs = drawn.map((d) => d[0]), ths = drawn.map((d) => d[2]);
    expect(Math.max(...xs) - Math.min(...xs)).toBeLessThan(1e-9);
    expect(Math.max(...ths) - Math.min(...ths)).toBeLessThan(1e-9);
  });

  it("follows a moving robot closely and smoothly", () => {
    const p = new PoseSmoother();
    const drawn = run(p, 3, (t) => [0.3 * t, 0, 0], { v: 0.3, w: 0 });
    const last = drawn.at(-1)!;
    expect(Math.abs(last[0] - 0.9)).toBeLessThan(0.05);
    for (let i = 1; i < drawn.length; i++) expect(drawn[i]![0]).toBeGreaterThanOrEqual(drawn[i - 1]![0] - 1e-9); // never steps back
  });

  it("glides to a new estimate when a standing robot is relocalized", () => {
    const p = new PoseSmoother();
    run(p, 1, () => [0, 0, 0], STILL);
    const drawn = run(p, 4, () => [0.12, 0, 0], STILL, 1000);
    expect(drawn[3]![0]).toBeLessThan(0.05); // not a jump
    expect(drawn.at(-1)![0]).toBeCloseTo(0.12, 3);
  });

  it("turns the short way across ±180°", () => {
    const p = new PoseSmoother();
    run(p, 1, () => [0, 0, deg(179)], { v: 0, w: 0.3 });
    const drawn = run(p, 2, () => [0, 0, deg(-179)], { v: 0, w: 0.3 }, 1000);
    for (const d of drawn) expect(Math.abs(d[2])).toBeGreaterThan(deg(170));
  });
});
