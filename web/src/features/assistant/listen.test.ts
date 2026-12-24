import { describe, expect, it } from "vitest";
import { PAUSE_S, RATE, To16k, Utterances, Waiting, wav } from "./listen";

let seed = 1;
const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
/** `s` seconds of noise at `db`, or with `beat` a voice: a tone that swells and falls four times a second. */
const sound = (s: number, db: number, beat = false) => Float32Array.from({ length: Math.round(s * RATE) }, (_, i) => {
  const a = 10 ** (db / 20) * 1.7;
  return beat ? a * Math.sin(i * 0.08) * (0.15 + 0.85 * Math.abs(Math.sin((i / RATE) * Math.PI * 4))) : a * (random() * 2 - 1);
});
const mix = (...parts: Float32Array[]) => {
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
};
const over = (a: Float32Array, room: number) => { const r = sound(a.length / RATE, room); return a.map((v, i) => v + r[i]!); };
/** The utterances found, in seconds, the sound coming in blocks as a microphone gives it. */
const heard = (s: Float32Array, ears = new Utterances()) => {
  const out: Float32Array[] = [];
  for (let i = 0; i < s.length; i += 43) out.push(...ears.feed(s.slice(i, i + 43)));
  return out.map((u) => u.length / RATE);
};

describe("listening all the time", () => {
  it("cuts what is said out of the quiet, with a little from before", () => {
    const got = heard(over(mix(sound(3, -90), sound(1.5, -25, true), sound(2, -90), sound(0.4, -25, true), sound(2, -90)), -60));
    expect(got).toHaveLength(2);
    expect(got[0]).toBeGreaterThan(1.5 + PAUSE_S);
    expect(got[0]).toBeLessThan(1.5 + PAUSE_S + 0.5);
    expect(got[1]).toBeLessThan(1.6); // short enough to go first
  });

  it("a breath does not cut a sentence in two", () => {
    expect(heard(over(mix(sound(2, -90), sound(1, -25, true), sound(0.4, -90), sound(1, -25, true), sound(2, -90)), -60))).toHaveLength(1);
  });

  it("a room of any loudness, a click and silence are nothing said", () => {
    for (const room of [-90, -60, -45, -30]) expect(heard(sound(10, room))).toEqual([]);
    expect(heard(over(mix(sound(2, -90), sound(0.03, -10), sound(2, -90)), -60))).toEqual([]);
  });

  it("a fan that starts becomes the room, and speech is heard over it", () => {
    const ears = new Utterances();
    expect(heard(mix(sound(3, -60), sound(6, -38)), ears).length).toBeLessThanOrEqual(1);
    const got = heard(over(mix(sound(1, -90), sound(1.5, -18, true), sound(2, -90)), -38), ears);
    expect(got).toHaveLength(1);
    expect(got[0]).toBeLessThan(3);
  });

  it("somebody who never pauses is cut at 15 s", () => {
    expect(heard(over(mix(sound(2, -90), sound(20, -25, true), sound(2, -90)), -60))[0]).toBeCloseTo(15, 0);
  });

  it("makes 16 kHz of what the microphone gives", () => {
    for (const rate of [48000, 44100, 16000]) {
      const down = To16k.from(rate);
      const tone = Float32Array.from({ length: rate }, (_, i) => Math.sin((i / rate) * 2 * Math.PI * 200));
      const parts = [down.feed(tone.slice(0, 1001)), down.feed(tone.slice(1001))];
      const got = mix(...parts);
      expect(Math.abs(got.length - RATE)).toBeLessThanOrEqual(1);
      expect(got[4020]).toBeCloseTo(Math.sin((4020.5 / RATE) * 2 * Math.PI * 200), 1);
    }
  });

  it("writes a WAV file the cockpit can read", async () => {
    const b = new DataView(await wav(Float32Array.from([0, 1, -1, 2])).arrayBuffer());
    expect(b.byteLength).toBe(52);
    expect([b.getUint32(24, true), b.getUint32(40, true), b.getInt16(46, true), b.getInt16(48, true), b.getInt16(50, true)]).toEqual([16000, 8, 32767, -32767, 32767]);
  });

  it("sends a short one first and lets go of old long ones", () => {
    const w = new Waiting();
    const u = (s: number) => new Float32Array(s * RATE);
    [5, 6, 7, 8, 1].forEach((s) => w.add(u(s)));
    expect(Array.from({ length: 5 }, () => w.next()).map((x) => x && x.length / RATE)).toEqual([1, 6, 7, 8, undefined]);
  });
});
