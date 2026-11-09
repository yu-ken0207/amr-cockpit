/** A touch stick this near the middle drives nothing, so a resting thumb does not creep. */
export const DEAD = 0.15;

/** How far a touch stick is pushed along one axis (-1..1), as a share of the way past the dead middle (0..1). */
export const pushed = (a: number) => Math.min(1, Math.max(0, (Math.abs(a) - DEAD) / (1 - DEAD)));
