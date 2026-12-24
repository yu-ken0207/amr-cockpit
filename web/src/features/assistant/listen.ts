/** Listening all the time (docs/assistant.md): where an utterance begins and ends, by loudness alone, on 16 kHz samples in the
 *  browser. The design (a floor that follows the room, a little sound from before, a pause that ends it) is after that of
 *  Freefall's audio/vad.py; the floor here is the quietest moment of the last seconds, so a fan that starts becomes the room. */
export const RATE = 16000;
const FRAME = 320; // 20 ms
const FRAME_S = FRAME / RATE;
const frames = (s: number) => Math.round(s / FRAME_S);
const MARGIN_DB = 10; // speech is so much above the room
const STAYS_DB = 7; // and goes on while it is so much above it
const QUIETEST_DB = -50; // below this nothing is speech, however quiet the room
const START = frames(0.08); // sound for so long opens an utterance: a click does not
const BEFORE = frames(0.3); // kept from before it opened
const ROOM = frames(2.5); // the room is the quietest moment of so long
export const PAUSE_S = 0.6; // quiet for so long ends it: how it was chosen is in docs/assistant.md
const LONGEST = frames(15);

const level = (s: Float32Array) => {
  let sum = 0;
  for (const v of s) sum += v * v;
  return sum > 0 ? Math.max(-90, 10 * Math.log10(sum / s.length)) : -90;
};

export class Utterances {
  private rest = new Float32Array(0);
  private kept: Float32Array[] = []; // the last moments, or the utterance once open
  private levels: number[] = [];
  private loud = 0; // frames of sound in a row
  private quiet = 0; // frames of quiet since the last sound
  private open = false;
  constructor(private pause = PAUSE_S) {}

  /** The utterances that ended within these samples. */
  feed(samples: Float32Array): Float32Array[] {
    const all = joined([this.rest, samples]);
    const out: Float32Array[] = [];
    let i = 0;
    for (; i + FRAME <= all.length; i += FRAME) {
      const got = this.frame(all.slice(i, i + FRAME));
      if (got) out.push(got);
    }
    this.rest = all.slice(i);
    return out;
  }

  private frame(s: Float32Array): Float32Array | null {
    this.levels.push(level(s));
    if (this.levels.length > ROOM) this.levels.shift();
    const db = this.levels[this.levels.length - 1]!;
    const sound = db > Math.max(QUIETEST_DB, this.room() + (this.open ? STAYS_DB : MARGIN_DB));
    this.kept.push(s);
    if (!this.open) {
      this.loud = sound ? this.loud + 1 : 0;
      if (this.kept.length > BEFORE + START) this.kept.shift();
      this.open = this.loud >= START;
      this.quiet = 0;
      return null;
    }
    this.quiet = sound ? 0 : this.quiet + 1;
    if (this.quiet < frames(this.pause) && this.kept.length < LONGEST) return null;
    const whole = joined(this.kept);
    this.kept = [];
    this.open = false;
    this.loud = 0;
    return whole;
  }

  /** The quietest 60 ms of the last seconds. */
  private room(): number {
    const l = this.levels;
    if (l.length < 3) return l[l.length - 1]!;
    let low = 0;
    for (let i = 2; i < l.length; i++) low = Math.min(low, (l[i]! + l[i - 1]! + l[i - 2]!) / 3);
    return low;
  }
}

function joined(parts: Float32Array[]): Float32Array {
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
}

/** Any rate made 16 kHz, each sample the mean of those it stands for. Carries what is left over to the next block. */
export class To16k {
  private sum = 0;
  private n = 0;
  private at = 0; // where the next sample of ours ends, in samples of theirs
  constructor(private step: number) { this.at = step; }
  static from(rate: number) { return new To16k(rate / RATE); }

  feed(s: Float32Array): Float32Array {
    const out: number[] = [];
    for (const v of s) {
      this.sum += v;
      this.n++;
      if (this.n >= this.at) {
        out.push(this.sum / this.n);
        this.at += this.step - this.n;
        this.sum = this.n = 0;
      }
    }
    return Float32Array.from(out);
  }
}

/** As a WAV file of 16 bits: what the cockpit takes. */
export function wav(s: Float32Array): Blob {
  const v = new DataView(new ArrayBuffer(44 + s.length * 2));
  const text = (at: number, t: string) => [...t].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); v.setUint32(4, 36 + s.length * 2, true); text(8, "WAVEfmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  text(36, "data"); v.setUint32(40, s.length * 2, true);
  s.forEach((x, i) => v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, x)) * 32767, true));
  return new Blob([v.buffer], { type: "audio/wav" });
}

const SHORT_S = 1.6; // with the pause at its end: long enough for "stop"
const WAITING = 3; // longer ones that wait for the one being understood; older ones are dropped, by then nobody expects them

/** What waits to be sent, one at a time: a short one, which may be a stop, goes before the others and is never dropped. */
export class Waiting {
  private short: Float32Array[] = [];
  private long: Float32Array[] = [];
  add(u: Float32Array) {
    if (u.length < SHORT_S * RATE) this.short.push(u);
    else this.long = [...this.long, u].slice(-WAITING);
  }
  next(): Float32Array | undefined { return this.short.shift() ?? this.long.shift(); }
}

const TAP = `registerProcessor("tap", class extends AudioWorkletProcessor {
  process([input]) { if (input[0]) this.port.postMessage(input[0].slice()); return true; }
});`;

/** The microphone, as 16 kHz samples, until the function returned is called. `gone`: it was taken away (unplugged, a phone call). */
export async function openMic(heard: (s: Float32Array) => void, gone: () => void): Promise<() => void> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const context = new AudioContext();
  const close = () => {
    context.onstatechange = null;
    stream.getTracks().forEach((k) => { k.onended = null; k.stop(); });
    void context.close();
  };
  try {
    const url = URL.createObjectURL(new Blob([TAP], { type: "text/javascript" }));
    await context.audioWorklet.addModule(url).finally(() => URL.revokeObjectURL(url));
    await context.resume();
  } catch (e) {
    close();
    throw e;
  }
  const tap = new AudioWorkletNode(context, "tap");
  const down = To16k.from(context.sampleRate);
  tap.port.onmessage = (e: MessageEvent<Float32Array>) => heard(down.feed(e.data));
  context.createMediaStreamSource(stream).connect(tap).connect(context.destination); // silent: it only has to be asked for sound
  stream.getTracks().forEach((k) => { k.onended = gone; });
  context.onstatechange = () => { if (context.state !== "running") gone(); };
  return close;
}
