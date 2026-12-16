/** A gamepad in the browser's standard layout (Xbox-style): which buttons and sticks drive.
 *  Hold LB to drive (let go and it stops): left stick forward and back, right stick steers; RB slow; B stop. */
export const LB = 4, RB = 5, B = 1;
export const LEFT_Y = 1, RIGHT_X = 2;

export interface PadRead { held: boolean; slow: boolean; stop: boolean; stick: [number, number] }

/** What a gamepad says now; y is forward (the stick pushed up). */
export function readPad(p: { buttons: readonly { pressed: boolean }[]; axes: readonly number[] }): PadRead {
  const btn = (i: number) => !!p.buttons[i]?.pressed;
  const axis = (i: number) => Math.max(-1, Math.min(1, p.axes[i] ?? 0));
  return { held: btn(LB), slow: btn(RB), stop: btn(B), stick: [axis(RIGHT_X), -axis(LEFT_Y)] };
}

/** The first gamepad connected, if any. */
export function firstPad(): Gamepad | null {
  try {
    return [...(navigator.getGamepads?.() ?? [])].find((g): g is Gamepad => !!g && g.connected) ?? null;
  } catch { // blocked by a permissions policy
    return null;
  }
}

/** Whether two stick positions differ enough to send again. */
export const moved = (a: [number, number], b: [number, number]) => Math.abs(a[0] - b[0]) > 0.02 || Math.abs(a[1] - b[1]) > 0.02;
